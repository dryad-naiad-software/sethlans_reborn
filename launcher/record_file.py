# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``<settings>/setup/launcher_children.json``: the launcher and its children (#610).

Each entry holds the role, the PID, the start mark (``shared.process_mark``)
and the program the system reports for the running process.

:func:`write` replaces the whole file atomically, owner-only from birth.
:func:`read` believes it only when this account wrote it: the ``setup/``
folder is no link and ours, the file is read without following a link
(``settings_file_io.read_owned_file``), is a regular file of ours, is
owner-only and at most :data:`MAX_BYTES`. Otherwise the whole record is
ignored with one reported line. In a record that counts, a bad entry is
dropped with one line. Neither function is ever a reason to stop a start:
:func:`read` does not raise.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, NamedTuple, Optional, Tuple

from shared import owner_only_acl, settings_file
from shared.data_folder_rules import is_link
from shared.launcher_names import LAUNCHER_CHILDREN_NAME
from shared.process_mark import StartMark
from shared.settings_file_io import atomic_replace, ensure_owner_only_dir, read_owned_file

MANAGER = "manager"
SETUP = "setup"
UNATTENDED_SETUP = "unattended_setup"
WORKER = "worker"
TRAY = "tray"
CADDY = "caddy"
ROLES = frozenset({MANAGER, SETUP, UNATTENDED_SETUP, WORKER, TRAY, CADDY})
LAUNCHER = "launcher"  # the role of the launcher's own entry, never of a child

MAX_BYTES = 64 * 1024
_MAX_PID = 2 ** 32
_MAX_STARTED = 1e18
Report = Callable[[str], None]


@dataclass(frozen=True)
class Entry:
    role: str
    pid: int
    mark: StartMark
    exe: str

    def as_json(self) -> dict:
        return {"role": self.role, "pid": self.pid, "started": self.mark.started,
                "boot_id": self.mark.boot_id, "exe": self.exe}


class Reading(NamedTuple):
    launcher: Optional[Entry] = None
    children: Tuple[Entry, ...] = ()


def record_path(settings_dir) -> Path:
    return Path(settings_dir) / settings_file.SETUP_SUBDIR / LAUNCHER_CHILDREN_NAME


def write(settings_dir, launcher: Optional[Entry], children) -> None:
    """Write the whole record; raises ``OSError`` when it could not be written."""
    path = record_path(settings_dir)
    ensure_owner_only_dir(path.parent.parent)
    ensure_owner_only_dir(path.parent)
    document = {"launcher": None if launcher is None else launcher.as_json(),
                "children": [entry.as_json() for entry in children]}
    atomic_replace(path, json.dumps(document).encode("utf-8"))


def _number(value, top, kinds) -> bool:
    return type(value) in kinds and 0 <= value < top and math.isfinite(value)


def _entry(raw, roles) -> Entry:
    """``raw`` as an :class:`Entry`; ``ValueError`` saying what is wrong with it."""
    if not isinstance(raw, dict):
        raise ValueError("not an object")
    role, pid, started = raw.get("role"), raw.get("pid"), raw.get("started")
    boot_id, exe = raw.get("boot_id"), raw.get("exe")
    if not isinstance(role, str) or role not in roles:
        raise ValueError("unknown role")
    if not _number(pid, _MAX_PID, (int,)) or pid == 0:
        raise ValueError("bad PID")
    if not _number(started, _MAX_STARTED, (int, float)):
        raise ValueError("bad start mark")
    if not isinstance(boot_id, str) or not isinstance(exe, str) or not exe:
        raise ValueError("wrong type")
    return Entry(role, pid, StartMark(started, boot_id), exe)


def _checked(raw, roles, report: Report) -> Optional[Entry]:
    try:
        return _entry(raw, roles)
    except ValueError as exc:
        report(f"An entry of the record of an earlier start's processes was dropped: {exc}")
        return None


def _load(path: Path) -> Optional[dict]:
    """The file's document; ``None`` when there is none; raises when it does not count."""
    folder = path.parent
    if not os.path.lexists(folder):
        return None
    if is_link(folder) or not owner_only_acl.is_owned_by_current_user(folder):
        raise ValueError("its folder is a link or belongs to another account")
    if not os.path.lexists(path):
        return None
    data = read_owned_file(path, MAX_BYTES, owner_only=True)
    if len(data) > MAX_BYTES:
        raise ValueError("it is too large")
    document = json.loads(data.decode("utf-8"))
    if not isinstance(document, dict) or not isinstance(document.get("children"), list):
        raise ValueError("it does not hold a record")
    return document


def read(settings_dir, report: Report) -> Reading:
    """The record that counts, else an empty one (module doc)."""
    try:
        document = _load(record_path(settings_dir))
        if document is None:
            return Reading()
    except Exception as exc:  # noqa: BLE001 - an unusable record never blocks anything
        why = str(exc).encode("ascii", "backslashreplace").decode("ascii")  # printable on any console
        report(f"The record of an earlier start's processes was ignored: {why}")
        return Reading()
    launcher = document.get("launcher")
    if launcher is not None:
        launcher = _checked(launcher, {LAUNCHER}, report)
    children = (_checked(raw, ROLES, report) for raw in document["children"])
    return Reading(launcher, tuple(entry for entry in children if entry is not None))
