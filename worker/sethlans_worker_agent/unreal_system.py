# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The operating system this worker reports for Unreal (#751).

The manager keeps the frames of one shot, and the memory results a card may
borrow from another machine, on one system.  ``NAMES`` is the one list of the
systems Unreal jobs run on: ``unreal_executor.system_table`` has a record for
each.  Imports nothing from ``unreal_executor``: the report of a worker whose
Unreal code failed to load names the system too.
"""
import sys

from shared.unreal.worker_report import LINUX, WINDOWS

NAMES = {'win32': WINDOWS, 'linux': LINUX}   # by ``sys.platform``


def current() -> str:
    """``'windows'`` or ``'linux'``; ``''`` on a system Unreal jobs do not run on."""
    return NAMES.get(sys.platform, '')
