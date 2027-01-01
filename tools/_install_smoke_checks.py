# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The checks of ``tools/install_smoke.py`` that need no running process.

Each ``*_problems`` function returns a list of problems (empty when all
is well), so the smoke can print every one before it fails. The readers
return ``None`` while a file the launcher writes is not there or not
complete yet.
"""

from __future__ import annotations

import configparser
import hashlib
import json
import pathlib
from typing import Mapping, Optional

from _setup_smoke_checks import scan_files

from shared import settings_file

SAVED_LOG = "Unattended setup from {path} saved (mode {mode})"
SKIPPED_LOG = "Nothing applied: "
# Answers of the running manager made from files of its bundle (#724): (method, path, status, a piece
# of the page). Nobody is signed in, so the API documentation is refused; the POST has no CSRF token.
PAGES = (
    ("GET", "/api/docs/", 401, b'"detail"'),
    ("GET", "/api/schema/", 401, b'"detail"'),
    ("GET", "/static/drf_spectacular_sidecar/swagger-ui-dist/swagger-ui-bundle.js", 200, b"SwaggerUIBundle"),
    ("POST", "/", 403, b"CSRF verification failed"),
)
# The same for the signed-in admin: (path, a piece of the page), each with status 200.
ADMIN_PAGES = (
    ("/api/docs/", b'id="swagger-ui"'),
    ("/api/schema/", b"openapi: "),
)
# Files no setup path may create any more (AC-7).
OLD_SETUP_FILES = frozenset({"topology.json", ".setup_complete", "pending_setup.json", ".wizard_done"})


def read_result(path: pathlib.Path) -> Optional[bytes]:
    """The ``--setup-result`` file once its one line is written (the launcher creates it empty first)."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    return data if data.endswith(b"\n") else None


def read_state(path: pathlib.Path) -> Optional[dict]:
    """``setup/launcher_state.json`` (``{"state", "port", "reason"}``), or ``None``."""
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return state if isinstance(state, dict) else None


def state_problems(state: Optional[dict], port: int) -> list[str]:
    """``RUNNING`` on the manager's port with no note (a note means the worker did not start)."""
    if state is None:
        return ["no launcher state yet"]
    problems = []
    if state.get("state") != "RUNNING":
        problems.append(f"the launcher state is {state.get('state')!r}, not 'RUNNING'")
    if state.get("port") != port:
        problems.append(f"the launcher state's port is {state.get('port')!r}, not {port}")
    if state.get("reason") is not None:
        problems.append(f"the launcher reports {state.get('reason')!r}")
    return problems


def health_problems(status: int, payload: object, *, mode: Optional[str]) -> list[str]:
    """``GET /api/health/``: 200 with a ``boot_id``, and ``mode`` when one is given (the manager's)."""
    if status != 200:
        return [f"health answered {status}, not 200"]
    if not isinstance(payload, dict):
        return ["health did not answer a JSON object"]
    problems = []
    if mode is not None and payload.get("mode") != mode:
        problems.append(f"health mode is {payload.get('mode')!r}, not {mode!r}")
    boot_id = payload.get("boot_id")
    if not isinstance(boot_id, str) or not boot_id:
        problems.append(f"health has no boot_id (got {boot_id!r})")
    return problems


def login_problems(status: int, body: bytes, username: str) -> list[str]:
    """``POST /api/auth/login/``: 200 for the admin the answers file named."""
    if status != 200:
        return [f"the admin's login answered {status}, not 200: {body[:300]!r}"]
    try:
        answer = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return ["the login answer is not JSON"]
    if not isinstance(answer, dict) or answer.get("username") != username:
        return [f"the login answer names {answer!r}, not {username!r}"]
    return []


def page_problems(request: str, status: int, body: bytes, *, expected: int, piece: bytes) -> list[str]:
    """One of :data:`PAGES`: the expected status, with the page itself and not some other answer (#724)."""
    if status != expected:
        return [f"{request} answered {status}, not {expected}: {body[:300]!r}"]
    return [] if piece in body else [f"{request} answered {status} without {piece.decode()!r}: {body[:300]!r}"]


def log_problems(text: str, answers: pathlib.Path, *, skipped: bool, mode: str) -> list[str]:
    """This run's part of ``logs/unattended-setup.log``: the save, or the skip with no save (FR-UA-5)."""
    saved = SAVED_LOG.format(path=answers, mode=mode)
    if skipped:
        problems = [] if SKIPPED_LOG in text else [f"the log does not say {SKIPPED_LOG.strip()!r}"]
        return problems + ([f"the log says {saved!r} on the second run"] if saved in text else [])
    return [] if saved in text else [f"the log does not say {saved!r}"]


def read_log_from(path: pathlib.Path, offset: int) -> tuple[str, int]:
    """``(text from offset, size)`` of a log; all of it when it is shorter (it was rotated)."""
    try:
        data = path.read_bytes()
    except OSError:
        return "", 0
    start = offset if len(data) >= offset else 0
    return data[start:].decode("utf-8", errors="replace"), len(data)


def finished_problems(ini: pathlib.Path, mode: str) -> tuple[Optional[str], list[str]]:
    """``(completed_at, problems)`` of ``sethlans.ini`` once the first start ran: setup finished
    in ``mode`` (``settings_file.setup_finished``) and no ``[first_admin]`` left (FR-FS, AC-5)."""
    problems = []
    finished = settings_file.setup_finished(ini)
    if finished != mode:
        problems.append(f"setup_finished() is {finished!r}, expected {mode!r}")
    parser = configparser.RawConfigParser(interpolation=None)
    try:
        parser.read_string(ini.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, configparser.Error) as exc:
        return None, problems + [f"cannot read {ini}: {exc}"]
    if parser.has_section("first_admin"):
        problems.append("[first_admin] is still in sethlans.ini after the first start")
    return parser.get("setup", "completed_at", fallback=None), problems


def unchanged_problems(path: pathlib.Path, sha256: str) -> list[str]:
    """The answers file still has the SHA-256 it had before the run (FR-UA-4)."""
    try:
        found = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError as exc:
        return [f"cannot read the answers file {path}: {exc}"]
    return [] if found == sha256 else ["the answers file was changed"]


def leak_problems(root: pathlib.Path, secrets: Mapping[str, str],
                  allowed: Mapping[str, pathlib.Path]) -> list[str]:
    """Each plain secret is in no file under ``root`` but its own (``allowed``) (AC-5)."""
    hits, unreadable = scan_files(root, {name: value.encode("utf-8") for name, value in secrets.items()})
    problems = [f"the plain {name} is in {path}" for name, paths in hits.items()
                for path in paths if path != allowed.get(name)]
    return problems + [f"could not scan {path}" for path in unreadable]


def old_file_problems(root: pathlib.Path, settings: pathlib.Path) -> list[str]:
    """No old setup file anywhere under ``root``, and no setup token once setup is closed (AC-7)."""
    problems = [f"{path} exists" for path in sorted(root.rglob("*")) if path.name in OLD_SETUP_FILES]
    token = settings / settings_file.SETUP_SUBDIR / "setup_token"
    if token.exists():
        problems.append(f"{token} exists, but unattended setup writes no setup token")
    return problems
