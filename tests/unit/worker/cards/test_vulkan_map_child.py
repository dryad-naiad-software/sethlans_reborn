# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The child that reads Vulkan's device list (UL-CARD-2)."""
import ctypes
import os

import pytest

from sethlans_worker_agent.cards import vulkan_map_child as child
from tests.unit.worker.cards._vulkan_stand_in import LLVMPIPE, RADV, StandIn


@pytest.fixture
def vulkan(monkeypatch):
    """Put a stand-in library where the child loads Vulkan."""
    def use(devices, **kwargs):
        stand_in = StandIn(devices, **kwargs)
        monkeypatch.setattr(child.ctypes, 'CDLL', lambda name: stand_in.library if name == 'libvulkan.so.1' else None)
        return stand_in
    return use


# Worked out by hand from vulkan_core.h (header version 341) with the 64-bit rules of C.
@pytest.mark.parametrize('structure, size, offsets', [
    (child.ApplicationInfo, 48, {'pNext': 8, 'pApplicationName': 16, 'pEngineName': 32, 'apiVersion': 44}),
    (child.InstanceCreateInfo, 64, {'flags': 16, 'pApplicationInfo': 24, 'enabledLayerCount': 32,
                                    'ppEnabledLayerNames': 40, 'enabledExtensionCount': 48,
                                    'ppEnabledExtensionNames': 56}),
    (child.ExtensionProperties, 260, {'specVersion': 256}),
    (child.DeviceLimits, 504, {'bufferImageGranularity': 48, 'maxBoundDescriptorSets': 64, 'minMemoryMapAlignment': 304,
                               'timestampPeriod': 424, 'nonCoherentAtomSize': 496}),
    (child.SparseProperties, 20, {'residencyNonResidentStrict': 16}),
    (child.DeviceProperties, 824, {'driverVersion': 4, 'vendorID': 8, 'deviceID': 12, 'deviceType': 16, 'deviceName': 20,
                                   'pipelineCacheUUID': 276, 'limits': 296, 'sparseProperties': 800}),
    (child.DeviceProperties2, 840, {'pNext': 8, 'properties': 16}),
    (child.DriverProperties, 536, {'pNext': 8, 'driverID': 16, 'driverName': 20, 'driverInfo': 276,
                                   'conformanceVersion': 532}),
    (child.PciBusInfo, 32, {'pciDomain': 16, 'pciBus': 20, 'pciDevice': 24, 'pciFunction': 28}),
])
def test_structures_have_the_layout_of_the_vulkan_header(structure, size, offsets):
    """UL-CARD-2: a driver writes into these; a wrong size is memory damage, a wrong offset a wrong card."""
    assert ctypes.sizeof(structure) == size
    assert {name: getattr(structure, name).offset for name in offsets} == offsets


def test_every_device_is_listed_in_vulkans_order_with_its_own_values(vulkan):
    """UL-CARD-2: raw order, a software device included; no layer and no extension is asked for."""
    stand_in = vulkan([LLVMPIPE, RADV])
    answer = child.answer()
    assert answer == {'schema': 1, 'bundled': [], 'devices': [
        {'index': 0, 'pci': None, 'vendor_id': 0x10005, 'device_id': 0, 'type': 4,
         'name': 'llvmpipe (LLVM 21.1.6, 256 bits)', 'driver_id': 13, 'driver_version': 1,
         'driver_info': 'Mesa 26.0.2-arch1.1'},
        {'index': 1, 'pci': [0, 0x23, 0, 0], 'vendor_id': 0x1002, 'device_id': 0x744C, 'type': 2,
         'name': 'AMD Radeon RX 7900 XT (RADV NAVI31)', 'driver_id': 3, 'driver_version': 0x06800002,
         'driver_info': 'Mesa 26.0.2-arch1.1'}]}
    assert stand_in.instance == {'type': 1, 'layers': 0, 'extensions': 0, 'application': 0, 'version': 0x00403000}


@pytest.mark.parametrize('kwargs, error, call, result', [
    ({'create': -9}, 'call', 'vkCreateInstance', -9),
    ({'listed': 5}, 'call', 'vkEnumeratePhysicalDevices', 5),       # VK_INCOMPLETE: the list grew meanwhile
    ({'count': 65}, 'too_many', 'vkEnumeratePhysicalDevices', 0),
])
def test_an_unsure_list_is_an_error_not_a_shorter_list(vulkan, kwargs, error, call, result):
    """UL-CARD-3: a list that may not be the one Unreal gets is no list."""
    vulkan([RADV], **kwargs)
    answer = child.answer()
    assert (answer['error'], answer['call'], answer['result']) == (error, call, result) and 'devices' not in answer


def test_no_library_and_a_library_without_a_function_have_their_own_words(vulkan, monkeypatch):
    """UL-CARD-2: the reason on the worker page tells them apart."""
    del vulkan([RADV]).library.vkGetPhysicalDeviceProperties2
    assert child.answer()['error'] == 'old_library'

    def missing(_name):
        raise OSError('libvulkan.so.1: cannot open shared object file: No such file or directory')
    monkeypatch.setattr(child.ctypes, 'CDLL', missing)
    assert child.answer()['error'] == 'no_library'


def test_only_shared_libraries_of_the_bundle_are_named(tmp_path):
    """UL-CARD-3: Python's own files and the system's libraries say nothing about the driver."""
    bundle = os.path.realpath(tmp_path)
    maps = '\n'.join(f'7f00-7f01 r-xp 00000000 08:01 77    {path}' for path in (
        os.path.join(bundle, 'libz.so.1'), os.path.join(bundle, 'libz.so.1'),
        os.path.join(bundle, 'libpython3.14.so.1.0'), os.path.join(bundle, '_ctypes.cpython-314-x86_64-linux-gnu.so'),
        os.path.join(bundle + '-other', 'libexpat.so.1'), '/usr/lib/libdrm.so.2'))
    assert child.bundled_libraries(maps + '\n7f02-7f03 rw-p 00000000 00:00 0\n', bundle) == ['libz.so.1']
