# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The manager's side of a failed wait for a worker: its state, its log, its Caddy's log and its worker rows (#669)."""

from tests._farm_state import enrolled_workers, masked_tail, process_state
from tests.e2e.log_capture import peek_log_files

TAIL_CHARS = 4000


def _process(name, proc):
    if proc is None:
        return f"{name}: not started"
    parts = [f"{name} (pid {proc.pid}): {process_state(proc)}"]
    for stream, text in zip(("stdout", "stderr"), peek_log_files(proc)):
        parts.append(f"--- {name} {stream} (last {TAIL_CHARS} characters) ---\n"
                     f"{masked_tail(text, TAIL_CHARS) or '(empty)'}")
    return "\n".join(parts)


def describe(manager_proc):
    """The text for a manager that ``start_manager`` returned; nothing is stopped."""
    return "\n".join([
        "Manager diagnosis:",
        enrolled_workers(manager_proc._db_path),
        _process("manager", manager_proc),
        _process("manager's Caddy", manager_proc._caddy_proc),
    ])
