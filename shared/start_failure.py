# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Why a child of the launcher could not go on (#359, FR-LN-6).

The launcher names a file in :data:`REASON_FILE_ENV` for the manager, setup
mode and the worker. On a fatal exit path the child calls :func:`report`:
one ``[ERROR] <reason>`` line on stderr for people, and the reason as
``{"reason": "..."}`` in that file, written whole, atomically and
owner-only; ``"waits_for"`` beside it names what the launcher may wait for
(:data:`DATA_FOLDER`, #928; :func:`read_waits_for`). The launcher takes the reason from the file alone
(:func:`read`), never from stderr, where any logged text could look like
an ``[ERROR]`` line. Without the variable nothing is written.

The reason is shown to people (setup mode's health answer only summarizes
it), so callers pass fixed or shortened texts, never a secret.

Stdlib only and Django-free.
"""
import json
import logging
import os
import sys
from typing import Optional

from shared.settings_file_io import atomic_replace, read_owned_file

logger = logging.getLogger(__name__)

REASON_FILE_ENV = "SETHLANS_START_REASON_FILE"
ERROR_PREFIX = "[ERROR]"
DATA_FOLDER = "data_folder"  # the data folder from setup is missing
# 500 characters, each at most 6 bytes in JSON, stay well inside the read limit.
MAX_CHARS = 500
MAX_BYTES = 4096


def report(reason: str, waits_for: Optional[str] = None) -> None:
    """Write the reason file, then print ``[ERROR] <reason>`` as one line to stderr.

    Never raises for a full disk or a closed stderr: the caller's exit goes on.
    """
    one_line = " ".join(str(reason).split())
    _write(one_line, waits_for)
    try:
        print(f"{ERROR_PREFIX} {one_line}", file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass  # stderr is closed or broken; there is nowhere left to say so


def _write(one_line: str, waits_for: Optional[str]) -> None:
    path = os.environ.get(REASON_FILE_ENV)
    if not path:
        return
    content = {"reason": one_line[:MAX_CHARS]}
    if waits_for is not None:
        content["waits_for"] = waits_for
    data = json.dumps(content, ensure_ascii=False).encode("utf-8", "replace")
    try:
        atomic_replace(path, data)
    except OSError as exc:  # the exit goes on; the launcher then names the exit code
        try:
            logger.warning("Could not write the failure reason: %s", exc)
        except ValueError:
            pass  # logging's own error report goes to stderr, which may be closed


def read(path) -> Optional[str]:
    """The reason in ``path``; ``None`` when there is none or the file is not as :func:`report` writes it."""
    return _text(path, "reason")


def read_waits_for(path) -> Optional[str]:
    """What the launcher may wait for, as the child named it in ``path``; ``None`` when it named nothing."""
    return _text(path, "waits_for")


def _text(path, key: str) -> Optional[str]:
    try:
        data = read_owned_file(path, MAX_BYTES)
        if len(data) > MAX_BYTES:
            return None
        content = json.loads(data.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    value = content.get(key) if isinstance(content, dict) else None
    return value if isinstance(value, str) else None
