# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How one system is named in Unreal's config files and descriptors (#755)."""
from dataclasses import dataclass
from typing import Tuple

from sethlans_worker_agent.unreal_executor import system_table


@dataclass(frozen=True)
class ConfigSystem:
    """``chain``: the platform folders Unreal reads, parents first (``IniParent`` in ``DataDrivenPlatformInfo.ini``)."""
    label: str
    ini_name: str                      # folder and file prefix: Config/<ini_name>/<ini_name>Engine.ini
    chain: Tuple[str, ...]
    target_settings: str               # the section of the project's platform settings
    module_platform: str               # its name in platform lists, and its folder under Binaries/
    device_profiles: Tuple[str, ...]   # the sections that are active in a render


WINDOWS = ConfigSystem(
    label='Windows', ini_name='Windows', chain=('VulkanPC', 'Windows'),
    target_settings='/Script/WindowsTargetPlatform.WindowsTargetSettings',
    module_platform='Win64',
    device_profiles=('Windows DeviceProfile', 'WindowsEditor DeviceProfile'))

LINUX = ConfigSystem(
    label='Linux', ini_name='Linux', chain=('VulkanPC', 'Unix', 'Linux'),
    target_settings=system_table.LINUX_TARGET_SETTINGS,
    module_platform='Linux',
    device_profiles=('Linux DeviceProfile', 'LinuxEditor DeviceProfile'))

# the systems that are given a project's Windows values, by the name of their ``system_table`` record
TARGETS = {system_table.LINUX.name: LINUX}
