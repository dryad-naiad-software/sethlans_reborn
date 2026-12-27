# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A Vulkan library made of C callbacks, for ``vulkan_map_child`` (UL-CARD-2).

It is called through the C calling convention and reads and writes memory at
the byte offsets of the 64-bit layout, worked out from ``vulkan_core.h`` and
written here as numbers, so a wrong structure on the other side shows.
"""
import ctypes
import struct
from types import SimpleNamespace

RADV = {'pci': (0, 0x23, 0, 0), 'driver_version': 0x06800002, 'vendor': 0x1002, 'device': 0x744C, 'type': 2,
        'name': b'AMD Radeon RX 7900 XT (RADV NAVI31)', 'driver_id': 3, 'driver_info': b'Mesa 26.0.2-arch1.1'}
LLVMPIPE = {'pci': None, 'driver_version': 1, 'vendor': 0x10005, 'device': 0, 'type': 4,
            'name': b'llvmpipe (LLVM 21.1.6, 256 bits)', 'driver_id': 13, 'driver_info': b'Mesa 26.0.2-arch1.1'}

_i32, _u32, _ptr = ctypes.c_int32, ctypes.c_uint32, ctypes.c_void_p
_U32P = ctypes.POINTER(_u32)


def _peek(address, code):
    return struct.unpack(code, ctypes.string_at(address, struct.calcsize(code)))[0]


def _poke(address, code, *values):
    data = struct.pack(code, *values)
    ctypes.memmove(address, data, len(data))


class StandIn:
    """``library`` has the four functions the child calls; ``instance`` keeps what it asked for."""

    def __init__(self, devices, create=0, listed=0, count=None):
        self.devices, self.create, self.listed, self.count = devices, create, listed, count
        self.instance = {}
        self.library = SimpleNamespace(
            vkCreateInstance=ctypes.CFUNCTYPE(_i32, _ptr, _ptr, _ptr)(self._create),
            vkEnumeratePhysicalDevices=ctypes.CFUNCTYPE(_i32, _ptr, _U32P, _ptr)(self._devices),
            vkEnumerateDeviceExtensionProperties=ctypes.CFUNCTYPE(_i32, _ptr, _ptr, _U32P, _ptr)(self._extensions),
            vkGetPhysicalDeviceProperties2=ctypes.CFUNCTYPE(None, _ptr, _ptr)(self._properties))

    def _create(self, info, _allocator, out):
        application = _peek(info + 24, 'Q')
        self.instance = {'type': _peek(info, 'i'), 'layers': _peek(info + 32, 'I'), 'extensions': _peek(info + 48, 'I'),
                         'application': _peek(application, 'i'), 'version': _peek(application + 44, 'I')}
        _poke(out, 'Q', 0x5EED)
        return self.create

    def _devices(self, instance, count, out):
        assert instance == 0x5EED
        if not out:
            count[0] = len(self.devices) if self.count is None else self.count
            return 0
        for position in range(len(self.devices)):
            _poke(out + 8 * position, 'Q', 0x1000 + position)
        return self.listed

    def _extensions(self, handle, _layer, count, out):
        names = [b'VK_KHR_swapchain'] + [b'VK_EXT_pci_bus_info'] * (self.devices[handle - 0x1000]['pci'] is not None)
        if not out:
            count[0] = len(names)
            return 0
        for position, name in enumerate(names):
            _poke(out + 260 * position, '256sI', name, 1)
        return 0

    def _properties(self, handle, out):
        device = self.devices[handle - 0x1000]
        assert _peek(out, 'i') == 1000059001
        _poke(out + 16, '5I256s', 0x00404145, device['driver_version'], device['vendor'], device['device'],
              device['type'], device['name'])
        ctypes.memset(out + 16 + 276, 0xFF, 16 + 504 + 20)  # the rest of the 824 bytes, which nobody reads
        chained = _peek(out + 8, 'Q')
        while chained:
            kind, following = _peek(chained, 'i'), _peek(chained + 8, 'Q')
            if kind == 1000196000:
                _poke(chained + 16, 'i256s256s4B', device['driver_id'], b'radv', device['driver_info'], 1, 4, 0, 0)
            elif kind == 1000212000:
                _poke(chained + 16, '4I', *device['pci'])
            chained = following
