# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
May this computer render Unreal at all? (#749, UL-ENG-4)

``closed_reason()`` is empty when the system has a record in ``system_table``
and the worker does not run as root where Unreal refuses that (it ends with
"Refusing to run with the root privileges." before it writes a log,
``UnixPlatformMemory.cpp:144``). A system whose record names a test variable
is off unless that variable is ``1``; the variable is read here and nowhere
else.
"""
import os

from sethlans_worker_agent.unreal_executor import posix_facts, system_table

ROOT_REASON = "Unreal Engine does not run as root; run the worker under an ordinary user account"


def closed_reason() -> str:
    """Why Unreal is off on this system, or ``''``."""
    record = system_table.find()
    if record is None or (record.test_variable and os.environ.get(record.test_variable, '') != '1'):
        return f"Unreal rendering is not available on {system_table.label()} yet"
    if record.refuses_root and posix_facts.current.euid() == 0:
        return ROOT_REASON
    return ''
