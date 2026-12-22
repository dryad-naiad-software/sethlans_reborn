# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Enumeration of the running processes without psutil's per-PID cache (issues #405, #606)."""
from typing import Iterator

import psutil


def fresh_processes() -> Iterator[psutil.Process]:
    """A new ``psutil.Process`` for every running PID.

    Not ``psutil.process_iter()``: it caches one instance per PID for the life of the worker. When a PID is
    reused between two of its calls, the cached instance still carries the earlier process's identity (and on
    Windows its name and image path): ``name()`` and ``exe()`` answer for the earlier process, ``ppid()`` and
    ``kill()`` refuse the new one.
    """
    for pid in psutil.pids():
        try:
            yield psutil.Process(pid)
        except (psutil.Error, OSError):
            continue
