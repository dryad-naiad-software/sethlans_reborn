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

``refused_setting()`` names a setting that keeps Unreal off on an open system:
a made-up memory size has no figures per process, and without them no start on
Vulkan can be shown to run on its card (UL-CARD-6).
"""
import os

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.unreal_executor import posix_facts, system_table

ROOT_REASON = "Unreal Engine does not run as root; run the worker under an ordinary user account"
VRAM_SETTING_REASON = ("SETHLANS_UNREAL_VRAM_MB cannot be used on {system}: Unreal there needs the measured graphics "
                       "memory. Remove the setting and restart the worker.")


def closed_reason() -> str:
    """Why Unreal is off on this system, or ``''``."""
    record = system_table.find()
    if record is None or (record.test_variable and os.environ.get(record.test_variable, '') != '1'):
        return f"Unreal rendering is not available on {system_table.label()} yet"
    if record.refuses_root and posix_facts.current.euid() == 0:
        return ROOT_REASON
    return ''


def refused_setting() -> str:
    """Why Unreal stays off until a setting is removed, or ``''`` (also while Unreal is switched off or closed)."""
    if not config_unreal.ENABLED or config_unreal.VRAM_MB <= 0 or closed_reason():
        return ''
    record = system_table.current()
    return VRAM_SETTING_REASON.format(system=record.label) if record.vulkan_cards else ''
