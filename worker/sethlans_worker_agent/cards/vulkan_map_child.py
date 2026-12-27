# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Vulkan's list of graphics devices, read in a child process (UL-CARD-2).

Unreal takes entry ``N`` of ``vkEnumeratePhysicalDevices`` for
``-graphicsadapter=N`` and sorts nothing. This program asks for the same list
the same way (the system's ``libvulkan.so.1``, no layers or extensions of its
own) and writes **one** JSON line::

    {"schema": 1, "devices": [{"index": 0, "pci": [0, 3, 0, 0], "vendor_id": 4098, "device_id": 29772,
     "type": 2, "name": "...", "driver_id": 3, "driver_version": 109060100, "driver_info": "Mesa 26.2.4"}],
     "bundled": []}

or ``{"schema": 1, "error": "no_library", "call": "", "result": 0, "text": "...", "bundled": []}``.
``pci`` is domain, bus, device and function, ``null`` when the driver does not
say. ``bundled`` names the shared libraries in this process that came from the
packaged worker's own folder; ``vulkan_map`` words a reason with it.

It is a process of its own because a driver can crash or hang the program that
loads it. Layers and drivers print to the standard output, so ``main`` first
moves the pipe it was given to a descriptor of its own and sends everything
else to nowhere.

**Self-contained on purpose:** only the standard library, so it runs as
``python -I <this file>`` from source and through the reserved first argument
``--sethlans-vulkan-map`` of a packaged worker (``run_worker.py``).

The structures are copied from ``vulkan_core.h`` (header version 341, the one
Unreal 5.8.4 ships); names and order are the header's.
"""
import ctypes
import json
import os
import sys

SCHEMA = 1
LIBRARY = 'libvulkan.so.1'
MAX_DEVICES = 64
MAX_EXTENSIONS = 4096
MAX_BUNDLED = 32
MAX_TEXT = 200

API_VERSION_1_3 = (1 << 22) | (3 << 12)  # VK_MAKE_API_VERSION(0, 1, 3, 0)
PCI_EXTENSION = b'VK_EXT_pci_bus_info'
# VkStructureType
_APPLICATION_INFO = 0
_INSTANCE_CREATE_INFO = 1
_DEVICE_PROPERTIES_2 = 1000059001
_DRIVER_PROPERTIES = 1000196000
_PCI_BUS_INFO_PROPERTIES = 1000212000

_u32, _i32, _f32, _u64 = ctypes.c_uint32, ctypes.c_int32, ctypes.c_float, ctypes.c_uint64  # VkDeviceSize is 64 bits


def _fields(*groups):
    """``(type, 'a b*3')`` groups as ctypes fields; ``b*3`` is an array of three."""
    fields = []
    for kind, names in groups:
        for text in names.split():
            name, _star, count = text.partition('*')
            fields.append((name, kind * int(count) if count else kind))
    return fields


class ApplicationInfo(ctypes.Structure):
    _fields_ = [('sType', _i32), ('pNext', ctypes.c_void_p), ('pApplicationName', ctypes.c_char_p),
                ('applicationVersion', _u32), ('pEngineName', ctypes.c_char_p), ('engineVersion', _u32),
                ('apiVersion', _u32)]


class InstanceCreateInfo(ctypes.Structure):
    _fields_ = [('sType', _i32), ('pNext', ctypes.c_void_p), ('flags', _u32),
                ('pApplicationInfo', ctypes.POINTER(ApplicationInfo)),
                ('enabledLayerCount', _u32), ('ppEnabledLayerNames', ctypes.c_void_p),
                ('enabledExtensionCount', _u32), ('ppEnabledExtensionNames', ctypes.c_void_p)]


class ExtensionProperties(ctypes.Structure):
    _fields_ = [('extensionName', ctypes.c_char * 256), ('specVersion', _u32)]


class DeviceLimits(ctypes.Structure):
    _fields_ = _fields(
        (_u32, 'maxImageDimension1D maxImageDimension2D maxImageDimension3D maxImageDimensionCube maxImageArrayLayers '
               'maxTexelBufferElements maxUniformBufferRange maxStorageBufferRange maxPushConstantsSize '
               'maxMemoryAllocationCount maxSamplerAllocationCount'),
        (_u64, 'bufferImageGranularity sparseAddressSpaceSize'),
        (_u32, 'maxBoundDescriptorSets maxPerStageDescriptorSamplers maxPerStageDescriptorUniformBuffers '
               'maxPerStageDescriptorStorageBuffers maxPerStageDescriptorSampledImages '
               'maxPerStageDescriptorStorageImages maxPerStageDescriptorInputAttachments maxPerStageResources '
               'maxDescriptorSetSamplers maxDescriptorSetUniformBuffers maxDescriptorSetUniformBuffersDynamic '
               'maxDescriptorSetStorageBuffers maxDescriptorSetStorageBuffersDynamic maxDescriptorSetSampledImages '
               'maxDescriptorSetStorageImages maxDescriptorSetInputAttachments maxVertexInputAttributes '
               'maxVertexInputBindings maxVertexInputAttributeOffset maxVertexInputBindingStride '
               'maxVertexOutputComponents maxTessellationGenerationLevel maxTessellationPatchSize '
               'maxTessellationControlPerVertexInputComponents maxTessellationControlPerVertexOutputComponents '
               'maxTessellationControlPerPatchOutputComponents maxTessellationControlTotalOutputComponents '
               'maxTessellationEvaluationInputComponents maxTessellationEvaluationOutputComponents '
               'maxGeometryShaderInvocations maxGeometryInputComponents maxGeometryOutputComponents '
               'maxGeometryOutputVertices maxGeometryTotalOutputComponents maxFragmentInputComponents '
               'maxFragmentOutputAttachments maxFragmentDualSrcAttachments maxFragmentCombinedOutputResources '
               'maxComputeSharedMemorySize maxComputeWorkGroupCount*3 maxComputeWorkGroupInvocations '
               'maxComputeWorkGroupSize*3 subPixelPrecisionBits subTexelPrecisionBits mipmapPrecisionBits '
               'maxDrawIndexedIndexValue maxDrawIndirectCount'),
        (_f32, 'maxSamplerLodBias maxSamplerAnisotropy'),
        (_u32, 'maxViewports maxViewportDimensions*2'),
        (_f32, 'viewportBoundsRange*2'),
        (_u32, 'viewportSubPixelBits'),
        (ctypes.c_size_t, 'minMemoryMapAlignment'),
        (_u64, 'minTexelBufferOffsetAlignment minUniformBufferOffsetAlignment minStorageBufferOffsetAlignment'),
        (_i32, 'minTexelOffset'), (_u32, 'maxTexelOffset'), (_i32, 'minTexelGatherOffset'),
        (_u32, 'maxTexelGatherOffset'),
        (_f32, 'minInterpolationOffset maxInterpolationOffset'),
        (_u32, 'subPixelInterpolationOffsetBits maxFramebufferWidth maxFramebufferHeight maxFramebufferLayers '
               'framebufferColorSampleCounts framebufferDepthSampleCounts framebufferStencilSampleCounts '
               'framebufferNoAttachmentsSampleCounts maxColorAttachments sampledImageColorSampleCounts '
               'sampledImageIntegerSampleCounts sampledImageDepthSampleCounts sampledImageStencilSampleCounts '
               'storageImageSampleCounts maxSampleMaskWords timestampComputeAndGraphics'),
        (_f32, 'timestampPeriod'),
        (_u32, 'maxClipDistances maxCullDistances maxCombinedClipAndCullDistances discreteQueuePriorities'),
        (_f32, 'pointSizeRange*2 lineWidthRange*2 pointSizeGranularity lineWidthGranularity'),
        (_u32, 'strictLines standardSampleLocations'),
        (_u64, 'optimalBufferCopyOffsetAlignment optimalBufferCopyRowPitchAlignment nonCoherentAtomSize'))


class SparseProperties(ctypes.Structure):
    _fields_ = _fields((_u32, 'residencyStandard2DBlockShape residencyStandard2DMultisampleBlockShape '
                              'residencyStandard3DBlockShape residencyAlignedMipSize residencyNonResidentStrict'))


class DeviceProperties(ctypes.Structure):
    _fields_ = [('apiVersion', _u32), ('driverVersion', _u32), ('vendorID', _u32), ('deviceID', _u32),
                ('deviceType', _i32), ('deviceName', ctypes.c_char * 256), ('pipelineCacheUUID', ctypes.c_uint8 * 16),
                ('limits', DeviceLimits), ('sparseProperties', SparseProperties)]


class DeviceProperties2(ctypes.Structure):
    _fields_ = [('sType', _i32), ('pNext', ctypes.c_void_p), ('properties', DeviceProperties)]


class DriverProperties(ctypes.Structure):
    _fields_ = [('sType', _i32), ('pNext', ctypes.c_void_p), ('driverID', _i32), ('driverName', ctypes.c_char * 256),
                ('driverInfo', ctypes.c_char * 256), ('conformanceVersion', ctypes.c_uint8 * 4)]


class PciBusInfo(ctypes.Structure):
    _fields_ = [('sType', _i32), ('pNext', ctypes.c_void_p), ('pciDomain', _u32), ('pciBus', _u32),
                ('pciDevice', _u32), ('pciFunction', _u32)]


_HANDLE = ctypes.c_void_p  # VkInstance, VkPhysicalDevice
_FUNCTIONS = (  # name, result, arguments
    ('vkCreateInstance', _i32, (ctypes.POINTER(InstanceCreateInfo), ctypes.c_void_p, ctypes.POINTER(_HANDLE))),
    ('vkEnumeratePhysicalDevices', _i32, (_HANDLE, ctypes.POINTER(_u32), ctypes.POINTER(_HANDLE))),
    ('vkEnumerateDeviceExtensionProperties', _i32,
     (_HANDLE, ctypes.c_char_p, ctypes.POINTER(_u32), ctypes.POINTER(ExtensionProperties))),
    ('vkGetPhysicalDeviceProperties2', None, (_HANDLE, ctypes.POINTER(DeviceProperties2))),
)


class VulkanError(Exception):
    """``args``: the error word, the Vulkan call, its result."""


def _load():
    try:
        library = ctypes.CDLL(LIBRARY)
    except OSError as exc:
        raise VulkanError('no_library', '', 0, str(exc)) from exc
    for name, result, arguments in _FUNCTIONS:
        function = getattr(library, name, None)
        if function is None:
            raise VulkanError('old_library', name, 0)
        function.restype, function.argtypes = result, arguments
    return library


def _checked(call: str, result: int) -> None:
    if result != 0:  # VK_INCOMPLETE too: the list grew while it was read
        raise VulkanError('call', call, result)


def _listed(call: str, function, before: tuple, kind, limit: int):
    """Vulkan's two calls for a list: how many there are, then the entries."""
    count = _u32(0)
    _checked(call, function(*before, ctypes.byref(count), None))
    if count.value > limit:
        raise VulkanError('too_many', call, 0)
    entries = (kind * max(1, count.value))()
    if count.value:
        _checked(call, function(*before, ctypes.byref(count), entries))
    return entries[:min(count.value, len(entries))]


def _instance(vk):
    application = ApplicationInfo(sType=_APPLICATION_INFO, apiVersion=API_VERSION_1_3)
    create = InstanceCreateInfo(sType=_INSTANCE_CREATE_INFO, pApplicationInfo=ctypes.pointer(application))
    instance = _HANDLE()
    _checked('vkCreateInstance', vk.vkCreateInstance(ctypes.byref(create), None, ctypes.byref(instance)))
    return instance


def _gives_address(vk, device) -> bool:
    call = 'vkEnumerateDeviceExtensionProperties'
    listed = _listed(call, getattr(vk, call), (device, None), ExtensionProperties, MAX_EXTENSIONS)
    return any(extension.extensionName == PCI_EXTENSION for extension in listed)


def _device(vk, index: int, handle: int) -> dict:
    device = _HANDLE(handle)
    driver = DriverProperties(sType=_DRIVER_PROPERTIES)
    bus = PciBusInfo(sType=_PCI_BUS_INFO_PROPERTIES)
    has_address = _gives_address(vk, device)
    if has_address:
        driver.pNext = ctypes.addressof(bus)
    answer = DeviceProperties2(sType=_DEVICE_PROPERTIES_2, pNext=ctypes.addressof(driver))
    vk.vkGetPhysicalDeviceProperties2(device, ctypes.byref(answer))
    found = answer.properties
    return {'index': index, 'pci': [bus.pciDomain, bus.pciBus, bus.pciDevice, bus.pciFunction] if has_address else None,
            'vendor_id': found.vendorID, 'device_id': found.deviceID, 'type': found.deviceType,
            'name': found.deviceName.decode('utf-8', 'replace'), 'driver_id': driver.driverID,
            'driver_version': found.driverVersion, 'driver_info': driver.driverInfo.decode('utf-8', 'replace')}


def read_devices(vk) -> list:
    """Every device in Vulkan's own order. The instance is left to the end of the process."""
    call = 'vkEnumeratePhysicalDevices'
    handles = _listed(call, getattr(vk, call), (_instance(vk),), _HANDLE, MAX_DEVICES)
    return [_device(vk, index, handle) for index, handle in enumerate(handles)]


def bundled_libraries(maps: str, bundle: str) -> list:
    """The shared libraries of ``/proc/self/maps`` below ``bundle``, without Python's own."""
    prefix, names = os.path.realpath(bundle).rstrip(os.sep) + os.sep, set()
    for line in maps.splitlines():
        path = line.split(None, 5)[5:]
        name = os.path.basename(path[0]) if path and path[0].startswith(prefix) else ''
        if '.so' in name and not name.startswith('libpython') and '.cpython-' not in name and '.abi3.' not in name:
            names.add(name)
    return sorted(names)[:MAX_BUNDLED]


def _bundled() -> list:
    bundle = getattr(sys, '_MEIPASS', None)
    if not bundle:
        return []
    try:
        with open('/proc/self/maps', encoding='utf-8', errors='replace') as handle:
            return bundled_libraries(handle.read(), bundle)
    except OSError:
        return []


def answer() -> dict:
    """What this program reports; an error of any kind is an answer too."""
    try:
        found = {'devices': read_devices(_load())}
    except VulkanError as exc:
        word, call, result, *text = exc.args
        found = {'error': word, 'call': call, 'result': result, 'text': ''.join(text)[:MAX_TEXT]}
    except Exception as exc:  # noqa: BLE001 - reported, never a traceback
        found = {'error': 'internal', 'call': '', 'result': 0, 'text': type(exc).__name__}
    return {'schema': SCHEMA, **found, 'bundled': _bundled()}


def main() -> None:
    """Write the answer to the pipe on the standard output and end the process."""
    pipe = os.dup(1)  # not inherited, so nothing else can write to it
    nowhere = os.open(os.devnull, os.O_WRONLY)
    os.dup2(nowhere, 1)
    with os.fdopen(pipe, 'wb') as out:
        out.write(json.dumps(answer()).encode('ascii') + b'\n')
    os._exit(0)  # a driver's own clean-up at the end could still crash or hang


if __name__ == '__main__':
    main()
