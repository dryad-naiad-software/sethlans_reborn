# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The graphics device Unreal says it took on Vulkan, against the card the worker asked for (UL-CARD-4, UL-CARD-5).

``VulkanWatch`` stands beside ``adapter_log.AdapterWatch`` and has the same
members (``line``, ``chosen``, ``found``, ``problem``, ``mismatch``). It reads
each new log line of a start with ``-graphicsadapter=N`` against the entry of
the card map made for that start. UE 5.8.4 writes, all in ``LogVulkanRHI``:

* ``VulkanRHI.cpp:215`` ``Using device at index 0 of 3 as specfified by command
  line...`` (sic), once per device selection, so several times: **every** one
  must have our number and our count;
* ``:210`` ``Tried to use graphics adapter at index ...`` (Warning): the number
  was past the end and the first device was taken; ``:194``, ``:220`` and
  ``:250`` ``HMD device at index``, ``Using first device (of``, ``Using
  preferred vendor device``: our number was not used;
  ``VulkanLinuxPlatform.cpp:194`` ``Using included Vulkan loader.``: Unreal took
  another Vulkan library than the map. Each is a mismatch;
* ``VulkanDevice.cpp:264-266`` (Display), for the device it took: ``- API=...
  Driver=0x... VendorId=0x...`` and ``- DeviceID=0x... Type=...``: vendor,
  device and the raw driver number must equal the entry.

A category's text follows ``Display: `` or ``Warning: `` unless it is plain
``Log`` (``OutputDeviceHelper.cpp:57-61``). Only whole lines count, anchored
after UE's time stamp, with bounded digits, so a project value that UE echoes
inside another line is no match. A project file that holds one of these texts
is refused before the start (``MARKER_TEXT``), because a quoted ini value can
write a whole line.

``missing`` is for a start that ended: an accepted render or warm-up must have
said all of it, also one whose hanging quit the worker ended. The log cannot tell two identical cards apart; ``card_proof``
does.
"""
import re
from typing import Optional

from sethlans_worker_agent.cards.vulkan_map import VulkanDevice
from sethlans_worker_agent.unreal_executor.pilot import _UE_PREFIX

UNKNOWN = 'unknown'  # adapter_log.UNKNOWN
_LINE = _UE_PREFIX + r'LogVulkanRHI: (?:(?:Display|Warning): )?'
_ANY = re.compile(_LINE, re.ASCII)
_USING = re.compile(_LINE + r'Using device at index ([0-9]{1,3}) of ([0-9]{1,3}) as spec[a-z]{1,12} by ', re.ASCII)
_IDS = re.compile(_LINE + r'- API=[0-9.]{1,20} \(0x[0-9a-fA-F]{1,8}\) Driver=0x([0-9a-fA-F]{1,8}) '
                  r'VendorId=0x([0-9a-fA-F]{1,8})\s*$', re.ASCII)
_DEVICE_ID = re.compile(_LINE + r'- DeviceID=0x([0-9a-fA-F]{1,8}) Type=', re.ASCII)
_NOT_OURS = tuple((re.compile(_LINE + text, re.ASCII), problem) for text, problem in (
    (r'Tried to use graphics adapter at index ', "0 (its list was too short)"),
    (r'HMD device at index ', "of a headset"),
    (r'Using preferred vendor device at index ', "of a preferred vendor"),
    (r'Using first device \(of ', "0 (the first one)"),
    (r'Using included Vulkan loader\.', "of its own Vulkan library"),
))

# UE turns a backslash with a line break into one space, so both count as the space (adapter_marker). Every line
# above needs the category at its start; the texts themselves are looked for too, as with the D3D12 text.
MARKER_TEXT = re.compile(r'[\s\\]*'.join(('LogVulkanRHI', ':')) + '|' + '|'.join(
    r'[\s\\]+'.join(text.split()) for text in (
        'using device at index', 'tried to use graphics adapter', 'hmd device at index', 'using preferred vendor device',
        r'using first device \(of', 'using included vulkan loader')), re.IGNORECASE)


class VulkanWatch:
    """The device lines of one start; ``device`` is the card's entry and ``count`` the length of its map."""

    def __init__(self, device: VulkanDevice, count: int):
        self.device, self.count = device, count
        self.chosen: Optional[int] = None
        self.problem = ''
        self._ids = self._device_id = False

    def line(self, text: str) -> bool:
        """Read one log line; true when it shows that Unreal is not on the card."""
        if self.problem or not _ANY.match(text):
            return False
        self.problem = self._using(text) or self._model(text) or next(
            (problem for pattern, problem in _NOT_OURS if pattern.match(text)), '')
        return bool(self.problem)

    def _using(self, text: str) -> str:
        match = _USING.match(text)
        if match is None:
            return ''
        index, count = int(match.group(1)), int(match.group(2))
        if self.chosen is None or index != self.device.index:
            self.chosen = index
        if (index, count) == (self.device.index, self.count):
            return ''
        return f"{index} of {count} (the worker's list has {self.count})"

    def _model(self, text: str) -> str:
        match = _IDS.match(text)
        if match is not None:
            self._ids = True
            driver, vendor = int(match.group(1), 16), int(match.group(2), 16)
            if vendor != self.device.vendor_id:
                return f"{self.device.index} (vendor {vendor:04x}, not the ticked card)"
            return '' if driver == self.device.driver_version else f"{self.device.index} (driver {driver:x}, not the card's)"
        match = _DEVICE_ID.match(text)
        if match is None:
            return ''
        self._device_id = True
        device = int(match.group(1), 16)
        return '' if device == self.device.device_id else f"{self.device.index} (device {device:04x}, not the ticked card)"

    @property
    def found(self) -> bool:
        """Unreal described the device it took."""
        return self._ids or self._device_id

    @property
    def mismatch(self) -> bool:
        return bool(self.problem)

    @property
    def proven(self) -> bool:
        """The log named our number, our count and the card's own ids, and nothing else."""
        return not self.problem and self.chosen is not None and self._ids and self._device_id

    def missing(self, ended_by_itself: bool, succeeded: bool) -> bool:
        """True when a start that ended must be taken for one on another card, as after a wrong line.

        One that succeeded needs every line. A failed one counts only when it ended by itself, took a device and
        never said which: failing before that, or between the right lines, is an ordinary failure.
        """
        if self.problem:
            return False
        if succeeded:
            return not self.proven
        return ended_by_itself and self.found and self.chosen is None
