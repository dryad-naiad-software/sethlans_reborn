# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The device lines of Unreal's log on Vulkan (UL-CARD-4, UL-CARD-5, UL-CARD-7).

The device lines are as UE 5.8.4 writes them on Linux, one set per make; those
that no log had are built from its format texts (``VulkanRHI.cpp:194-250``,
``VulkanLinuxPlatform.cpp:194``).
"""
import pytest

from sethlans_worker_agent.cards.vulkan_map import VulkanDevice
from sethlans_worker_agent.unreal_executor.vulkan_log import MARKER_TEXT, VulkanWatch

STAMP = '[2026.01.02-03.04.05:678][  0]'
CARD = VulkanDevice(1, 'pci:0000:23:00.0', 0x1002, 0x744C, 2, 'AMD Radeon RX 7900 XT (RADV NAVI31)', 3, 0x6802004,
                    'Mesa 26.2.4')
NVIDIA = VulkanDevice(0, 'pci:0000:01:00.0', 0x10DE, 0x2C05, 2, 'NVIDIA GeForce RTX 5070 Ti', 4, 0x99D1C280, '615.71.10')
USING = STAMP + 'LogVulkanRHI: Using device at index 1 of 3 as specfified by command line...'
NAME = STAMP + 'LogVulkanRHI: Display: - DeviceName: AMD Radeon RX 7900 XT (RADV NAVI31)'
IDS = STAMP + 'LogVulkanRHI: Display: - API=1.4.354 (0x404162) Driver=0x6802004 VendorId=0x1002'
DEVICE = STAMP + 'LogVulkanRHI: Display: - DeviceID=0x744c Type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'
GOOD = (USING, USING, NAME, IDS, DEVICE, USING)
NVIDIA_LINES = tuple(STAMP + 'LogVulkanRHI: ' + text for text in (
    'Using device at index 0 of 3 as specfified by command line...', 'Display: - DeviceName: NVIDIA GeForce RTX 5070 Ti',
    'Display: - API=1.4.351 (0x40415f) Driver=0x99d1c280 VendorId=0x10de',
    'Display: - DeviceID=0x2c05 Type=VK_PHYSICAL_DEVICE_TYPE_DISCRETE_GPU'))


def read(*lines, card=CARD):
    watch = VulkanWatch(card, 3)
    return watch, [watch.line(line) for line in lines]


@pytest.mark.parametrize('card, lines', [(CARD, GOOD), (NVIDIA, NVIDIA_LINES)], ids=['AMD', 'NVIDIA'])
def test_the_right_lines_prove_the_card(card, lines):
    """UL-CARD-4, UL-CARD-5: number, count, vendor, device and driver as in the map."""
    watch, stops = read(*lines, card=card)
    assert watch.proven and not any(stops) and (watch.chosen, watch.mismatch) == (card.index, False)
    assert not watch.missing(ended_by_itself=True, succeeded=True)


@pytest.mark.parametrize('line, words', [
    (USING.replace('index 1', 'index 0'), '0 of 3'),
    (USING.replace('of 3', 'of 2'), '1 of 2'),
    (STAMP + 'LogVulkanRHI: Warning: Tried to use graphics adapter at index 1 as specified by command line, but only '
             '1 Adapter(s) found. Falling back to first device...', 'too short'),
    (STAMP + 'LogVulkanRHI: HMD device at index 1 of 3 being used as default...', 'headset'),
    (STAMP + 'LogVulkanRHI: Using preferred vendor device at index 1 of 3...', 'preferred vendor'),
    (STAMP + 'LogVulkanRHI: Using first device (of 3) without any sorting as specfified by command line...', 'first'),
    (STAMP + 'LogVulkanRHI: Display: Using included Vulkan loader.', 'own Vulkan library'),
    (IDS.replace('0x1002', '0x10de'), 'vendor 10de'),
    (IDS.replace('0x6802004', '0x6801004'), 'driver 6801004'),
    (DEVICE.replace('0x744c', '0x7448'), 'device 7448'),
])
def test_one_wrong_line_among_right_ones_stops_the_start(line, words):
    """UL-CARD-4, UL-CARD-5, UL-CARD-7: at once, and right lines after it change nothing."""
    watch, stops = read(USING, line, *GOOD)
    assert stops[:3] == [False, True, False]
    assert watch.mismatch and not watch.proven and words in watch.problem


def test_a_text_inside_another_line_is_no_device_line():
    """UL-CARD-4: a project value that Unreal echoes neither proves nor stops a start."""
    watch, stops = read(*(STAMP + f'LogConfig: Set CVar [[a:{line[len(STAMP):]}]]' for line in GOOD),
                        ' ' + USING, USING.replace('index 1', 'index 0').replace('LogVulkanRHI', 'LogVulkanRHIx'),
                        USING.replace('index 1', 'index 1111'))
    assert not any(stops) and watch.chosen is None and not watch.found


@pytest.mark.parametrize('lines, succeeded, missing', [
    ((), True, True),                       # the category turned off by the project
    ((USING, IDS), True, True),
    ((IDS, DEVICE), True, True),
    ((), False, False),                     # failed before the graphics device
    ((USING,), False, False),               # failed right after the number
    ((IDS, DEVICE), False, True),           # took a device and never said which
])
def test_a_start_that_ended_without_the_lines(lines, succeeded, missing):
    """UL-CARD-4: a mismatch when it succeeded, also when the worker ended its hanging quit; an early failure is not."""
    watch = read(*lines)[0]
    assert watch.missing(ended_by_itself=True, succeeded=succeeded) is missing
    assert watch.missing(ended_by_itself=False, succeeded=succeeded) is succeeded


@pytest.mark.parametrize('text', [
    'Key="a\\nLogVulkanRHI: Using device at index 0 of 1"', 'logvulkanrhi : x', 'using  DEVICE \\\n at index 0',
    'Tried to use graphics adapter', 'HMD device at index', 'Using preferred vendor device', 'Using first device (of 2)',
    'Using included Vulkan loader.',
])
def test_a_project_text_that_could_write_a_device_line_is_known(text):
    """UL-CARD-4: a quoted ini value can write a whole log line, so such a project is refused."""
    assert MARKER_TEXT.search(text)


@pytest.mark.parametrize('text', ['[Core.Log]\nLogVulkanRHI=Verbose', 'r.GraphicsAdapter=0', 'Vulkan loader'])
def test_ordinary_project_settings_are_no_marker(text):
    """UL-CARD-4: common settings stay allowed."""
    assert not MARKER_TEXT.search(text)
