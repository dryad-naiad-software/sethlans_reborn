# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Did Unreal end because the graphics card had no memory left (Vulkan, #778)?

Unreal ends with one of three texts, the first two on the line after ``Fatal error:`` (``VulkanMemory.cpp``, the
third ``VulkanUtil.cpp``)::

    Out Of Memory, trying to allocate 134217728 bytes
    Out of Local Memory, Requested65536.00KB MemTypeIndex=0          also Host or ?
    LogVulkanRHI: Error: <call> failed, VkResult=-2                  VK_ERROR_OUT_OF_DEVICE_MEMORY

The first two do not say which memory was full: both are also written for main memory, "Local" and "Host" are only
the driver's result, and the number is 0 when Unreal did not pass one on. So they count only after a warning that an
allocation failed in the card's own memory::

    LogVulkanRHI: Warning: Failed to allocate Device Memory, Requested=65536.00Kb MemTypeIndex=1

The type's heap must be the one Unreal calls its primary heap in the lists it writes when it opens the card::

    LogVulkanRHI: Display:   0: Flags 0x1 - Size 17094934528 (16303.00 MB) - Used 0 (0.00%) - DeviceLocal - PrimaryHeap
    LogVulkanRHI: Display:   1: Flags 0x00001 - Heap  0 - VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT

``DeviceLocal`` alone is no proof: a card can have a small second heap with that flag. The warning alone is none
either: Unreal then takes main memory and goes on. Without the lists or the warning the answer is no.
"""
import os
import re
from typing import Dict, Iterable, Optional, Set

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.unreal_executor.log_tail import MB, iter_log_lines

_PRIMARY_HEAP = re.compile(r'LogVulkanRHI: Display: +(\d+): Flags 0x[0-9a-f]+ - Size .{1,200} - PrimaryHeap', re.ASCII)
_TYPE = re.compile(r'LogVulkanRHI: Display: +(\d+): Flags 0x[0-9a-f]+ - Heap +(\d+) - ', re.ASCII)
_NOT_ALLOCATED = re.compile(r'LogVulkanRHI: Warning: Failed to allocate Device Memory, Requested=.{1,40} MemTypeIndex=(\d+)',
                            re.ASCII)
_CALL_FAILED = re.compile(r'LogVulkanRHI: Error: .{1,512}? failed, VkResult=-2\b', re.ASCII)
_ENDED = re.compile(r'Out Of Memory, trying to allocate \d|Out of (?:Local|Host|\?) Memory, Requested', re.ASCII)


def ran_out(lines: Iterable[str]) -> bool:
    """The log of a start that failed says that the card's own memory was full."""
    primary: Optional[str] = None
    heap_of: Dict[str, str] = {}
    failed: Set[str] = set()  # the memory types an allocation failed in
    for line in lines:
        if line.startswith('Out '):
            if _ENDED.match(line) and primary is not None and any(heap_of.get(kind) == primary for kind in failed):
                return True
        elif 'LogVulkanRHI: ' not in line:
            continue
        elif _CALL_FAILED.search(line):
            return True
        elif found := _NOT_ALLOCATED.search(line):
            failed.add(found[1])
        elif found := _TYPE.search(line):
            heap_of[found[1]] = found[2]
        elif found := _PRIMARY_HEAP.search(line):
            primary = found[1]
    return False


def log_says_full(path) -> bool:
    """``ran_out`` for a log file; no for one that cannot be read or is over the size limit of logs."""
    try:
        return os.stat(path).st_size <= config_unreal.LOG_MAX_MB * MB and ran_out(iter_log_lines(path))
    except OSError:
        return False
