# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A Linux machine with two identical cards for the Unreal card tests: the cards as the operating system lists them
(no DXGI number), Vulkan's list with a software device between them, and the log lines Unreal writes on the second.
"""
from sethlans_worker_agent import config_compute
from sethlans_worker_agent.cards import inventory
from sethlans_worker_agent.cards.os_probe import OsCard
from sethlans_worker_agent.cards.vulkan_map import VulkanDevice, VulkanMap

FIRST, CARD = 'pci:0000:03:00.0', 'pci:0000:23:00.0'
NAME = 'AMD Radeon RX 7900 XT'
VULKAN_NAME, DRIVER = 'AMD Radeon RX 7900 XT (RADV NAVI31)', 'Mesa 26.2.4-arch1'
ENTRY = VulkanDevice(2, CARD, 0x1002, 0x744C, 2, VULKAN_NAME, 3, 0x6802004, DRIVER)
GOOD_MAP = VulkanMap((ENTRY._replace(index=0, key=FIRST), VulkanDevice(1, None, 0x10005, 0, 4, 'llvmpipe', 13, 1, ''), ENTRY))
WITHOUT_CARD = VulkanMap(GOOD_MAP.devices[:2])
_STAMP = '[2026.01.02-03.04.05:678][  0]LogVulkanRHI: '
LINES = tuple(_STAMP + text for text in (
    'Using device at index 2 of 3 as specfified by command line...',
    'Display: - API=1.4.354 (0x404162) Driver=0x6802004 VendorId=0x1002',
    'Display: - DeviceID=0x744c Type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'))
WRONG_LINE = LINES[0].replace('index 2', 'index 0')


def open_every_make(monkeypatch):
    """The cards here are of a make Unreal was not tested on under Linux: open it, as for a test on a real one."""
    monkeypatch.setenv('SETHLANS_UNREAL_LINUX_TEST', '1')


def machine_inventory():
    return inventory.build(tuple(OsCard(key, NAME, 0x1002, 0x744C, revision_id=0xCC, by_vulkan=True)
                                 for key in (FIRST, CARD)), None, platform_name='linux')


def section(*ticked):
    return config_compute.ComputeSection(method='cpu', cards=tuple(
        {'key': key, 'vendor_id': 0x1002, 'device_id': 0x744C, 'revision_id': 0xCC, 'name': NAME}
        for key in ticked or (FIRST, CARD)))
