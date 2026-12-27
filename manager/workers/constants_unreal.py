# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The operating system a worker renders Unreal jobs on.

``unreal_capabilities.system`` of the heartbeat and ``Job.unreal_system``
hold one of :data:`UNREAL_SYSTEMS`, or ``''`` when the worker did not say.
Unreal draws the same shot slightly differently on each system, so the
frames of one shot and the memory results of one card stay on one system.
"""

from shared.unreal.worker_report import LINUX, WINDOWS

UNREAL_SYSTEMS = (LINUX, WINDOWS)
# What ``unreal_capabilities.system`` may read back as.
UNREAL_SYSTEM_VALUES = ('', LINUX, WINDOWS)
SYSTEM_LABELS = {LINUX: 'Linux', WINDOWS: 'Windows'}


def system_labels(systems):
    """``'Linux and Windows'``: the names of ``systems`` in a fixed order, so a text never varies."""
    return ' and '.join(SYSTEM_LABELS[system] for system in UNREAL_SYSTEMS if system in systems)
