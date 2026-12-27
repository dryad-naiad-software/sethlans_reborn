# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The operating system this worker reports for Unreal (#751).

The manager keeps the frames of one shot, and the memory results a card may
borrow from another machine, on one system.  Imports nothing from
``unreal_executor``: the report of a worker whose Unreal code failed to load
names it too.
"""
import sys

from shared.unreal.worker_report import LINUX, WINDOWS

_SYSTEMS = {'win32': WINDOWS, 'linux': LINUX}


def current() -> str:
    """``'windows'`` or ``'linux'``; ``''`` on a system Unreal jobs do not run on."""
    return _SYSTEMS.get(sys.platform, '')
