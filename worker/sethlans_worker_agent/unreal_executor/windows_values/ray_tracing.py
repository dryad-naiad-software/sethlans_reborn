# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Whether a project needs ray tracing, and whether this card's driver has it (#755, UL-PIC-3).

Unreal 5.8.4 turns ray tracing off with Mesa RADV before 26.0.0 and with
AMD's own drivers (``VulkanRHI.cpp``). Both show in the card's Vulkan driver
number and version, so such a project is refused before the start. An unknown
driver is not judged: the log decides (``log_checks``).
"""
from typing import Iterable, Tuple

from sethlans_worker_agent.unreal_executor.windows_values import key_table
from sethlans_worker_agent.unreal_executor.windows_values.ini_layers import Branch

CVAR = 'r.RayTracing'
# where a project sets it, the stronger one first (console variable priorities in ``IConsoleManager.h``)
_SECTIONS = ('ConsoleVariables', 'SystemSettings', '/Script/Engine.RendererOverrideSettings',
             '/Script/Engine.RendererSettings')

AMD_PROPRIETARY, AMD_OPEN_SOURCE, MESA_RADV = 1, 2, 3   # VkDriverId (vulkan_core.h)
_RADV_WORKS_FROM = 26 << 22                             # VK_MAKE_VERSION(26, 0, 0)

OLD_MESA = ("Ray tracing is off with this graphics driver (Mesa {version}). Update Mesa to 26 or newer, or render this "
            "project on another computer.")
AMD_DRIVER = ("Ray tracing is off with this graphics driver (AMD's own Vulkan driver). Use Mesa 26 or newer, or render "
              "this project on another computer.")


def wanted(windows: Branch, mode: str, overrides: Iterable[Tuple[str, str]] = ()) -> bool:
    """Whether the project renders with ray tracing on Windows; ``overrides``: the CVars of the job's command line."""
    if mode == key_table.DISABLED:
        return False
    values = [value for name, value in overrides if name.lower() == CVAR.lower()][-1:]
    values += [windows.last(section, CVAR).text for section in _SECTIONS]
    return key_table.to_bool(next((str(value) for value in values if value != ''), '0'))


def driver_refusal(card) -> str:
    """Why this card's driver has no ray tracing in Unreal, or ``''``.

    ``card``: its entry of the Vulkan map (``driver_id``, ``driver_version`` as raw numbers), ``None``: not known."""
    driver, version = (None, None) if card is None else (card.driver_id, card.driver_version)
    if driver in (AMD_PROPRIETARY, AMD_OPEN_SOURCE):
        return AMD_DRIVER
    if driver == MESA_RADV and isinstance(version, int) and version < _RADV_WORKS_FROM:
        return OLD_MESA.format(version=f"{version >> 22}.{version >> 12 & 0x3FF}.{version & 0xFFF}")
    return ''
