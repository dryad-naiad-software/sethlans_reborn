# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The model name of a graphics card on Linux, from the files of its driver (#893).

- NVIDIA: the ``Model:`` line of ``/proc/driver/nvidia/gpus/<address>/information``.
- AMD: ``amdgpu.ids`` of libdrm, by device and revision id; a line for one board (subsystem ids) comes first.

Other makes have no such file. ``listed_name`` looks in the system's list of PCI devices (``pci.ids``) for what
these do not know, mostly graphics built into a processor (#904).

A name only labels the card, so every fault here means "no name": a missing or oversized file, odd content, any
error. No program is started. What was read once is kept for the process, so the driver is not asked again at
each card check and a card keeps its name between checks.
"""
import logging
import os
import re
from typing import Dict, Optional, Tuple

from sethlans_worker_agent.cards.identity import clean_name

logger = logging.getLogger(__name__)

NVIDIA, AMD = 0x10DE, 0x1002
NVIDIA_FILE = 'proc/driver/nvidia/gpus/{address}/information'
AMD_FILES = ('usr/share/libdrm/amdgpu.ids', 'opt/amdgpu/share/libdrm/amdgpu.ids')
INFORMATION_CAP = 16 * 1024
IDS_CAP = 1024 * 1024  # the real file has about 25 KB
PCI_FILES = ('usr/share/misc/pci.ids', 'usr/share/hwdata/pci.ids')
PCI_CAP = 16 * 1024 * 1024  # the real file has about 1.5 MB, 40,000 lines
_CHIP_AND_MODEL = re.compile(r'(.+?) ?\[([^\[\]]+)\]')

# (file, vendor, device) -> name; the file of a slot follows the slot, the ids follow the card in it.
_nvidia_names: Dict[Tuple[str, int, int], str] = {}
# file -> {(device, revision) or (device, revision, board vendor, board device): name}
_amd_tables: Dict[str, Dict[Tuple[int, ...], str]] = {}
# (file, vendor) -> {device id as in the file: text}
_pci_blocks: Dict[Tuple[str, int], Dict[str, str]] = {}


def reset_for_tests() -> None:
    """Forget what was read. Test-only hook."""
    _nvidia_names.clear()
    _amd_tables.clear()
    _pci_blocks.clear()


def _read(path: str, cap: int) -> Optional[str]:
    try:
        with open(path, 'rb') as handle:
            data = handle.read(cap + 1)
    except OSError:
        return None
    return data.decode('utf-8', errors='replace') if len(data) <= cap else None


def _nvidia_name(address: str, device_id: int, root: str) -> str:
    path = os.path.join(root, NVIDIA_FILE.format(address=address))
    known = _nvidia_names.get((path, NVIDIA, device_id))
    if known:
        return known
    for line in (_read(path, INFORMATION_CAP) or '').splitlines():
        label, _colon, value = line.partition(':')
        if label.strip() == 'Model':
            name = clean_name(value)
            if name and name.lower() != 'unknown':
                _nvidia_names[path, NVIDIA, device_id] = name
                return name
            break
    return ''


def _hex_pair(first: str, second: str) -> Optional[Tuple[int, int]]:
    try:
        return int(first, 16), int(second, 16)
    except ValueError:
        return None


def _parse_ids(text: str) -> Dict[Tuple[int, ...], str]:
    """``device, revision, name`` lines; an indented ``board vendor, board device, name`` belongs to the one above."""
    table: Dict[Tuple[int, ...], str] = {}
    chip: Optional[Tuple[int, int]] = None
    for line in text.splitlines():
        fields = line.split(',', 2)
        if line.startswith('#') or len(fields) != 3:
            continue
        pair, name = _hex_pair(fields[0], fields[1]), clean_name(fields[2])
        board = line[0].isspace()
        if not board:
            chip = pair
        if pair is None or chip is None or not name:
            continue
        table.setdefault(chip + pair if board else pair, name)
    return table


def _amd_name(device_id: int, revision_id: Optional[int], board: Tuple[Optional[int], Optional[int]], root: str) -> str:
    if revision_id is None:
        return ''  # one device id covers several models
    for file in AMD_FILES:
        path = os.path.join(root, file)
        if path not in _amd_tables:
            text = _read(path, IDS_CAP)
            if text is None:
                continue
            _amd_tables[path] = _parse_ids(text)
        table = _amd_tables[path]
        name = table.get((device_id, revision_id) + board) or table.get((device_id, revision_id))
        if name:
            return name
    return ''


def driver_name(address: str, vendor_id: int, device_id: int, revision_id: Optional[int] = None,
                board: Tuple[Optional[int], Optional[int]] = (None, None), root: str = '/') -> str:
    """The card's model name, or ``''``. ``address`` is ``0000:01:00.0``, ``board`` the subsystem ids; never raises."""
    try:
        if vendor_id == NVIDIA:
            return _nvidia_name(address, device_id, root)
        if vendor_id == AMD:
            return _amd_name(device_id, revision_id, board, root)
    except Exception:  # a name must never cost the card
        logger.debug("The driver's name of the graphics card at %s could not be read.", ascii(address), exc_info=True)
    return ''


def _pci_block(path: str, vendor_id: int) -> Optional[Dict[str, str]]:
    """The devices of one vendor; ``None`` when the file cannot be read, empty for a vendor or file without use.

    A vendor's line starts with its id, its devices follow with one tab, their boards (left out) with two. The
    same device id stands below several vendors, so only this block is looked at; reading stops at its end.
    """
    wanted, inside, size, devices = f'{vendor_id:04x}', False, 0, {}
    try:
        with open(path, 'rb') as handle:
            while raw := handle.readline(PCI_CAP + 1 - size):
                size += len(raw)
                if size > PCI_CAP:
                    return {}
                line = raw.decode('utf-8', errors='replace').rstrip()
                if not line or line.startswith('#'):
                    continue
                if not line.startswith('\t'):
                    if inside:
                        break
                    inside = line[:5].lower() == f'{wanted} '
                elif inside and not line.startswith('\t\t'):
                    devices[line[1:5].lower()] = clean_name(line[5:])
    except OSError:
        return None
    return devices


def listed_name(maker: str, vendor_id: int, device_id: int, root: str = '/') -> str:
    """``AMD Radeon Graphics (Granite Ridge)`` from ``Granite Ridge [Radeon Graphics]``, or ``''``; never raises.

    The model in brackets is the name people know. The chip stays behind it, because the model can be as general
    as here or list several cards. An entry without brackets is used as it is.
    """
    try:
        for file in PCI_FILES:
            place = os.path.join(root, file), vendor_id
            if place not in _pci_blocks:
                block = _pci_block(*place)
                if block is None:
                    continue
                _pci_blocks[place] = block
            text = _pci_blocks[place].get(f'{device_id:04x}')
            if text:
                parts = _CHIP_AND_MODEL.fullmatch(text)
                name = f'{parts[2]} ({parts[1]})' if parts else text
                return clean_name(name if name.lower().startswith(f'{maker} '.lower()) else f'{maker} {name}')
    except Exception:  # as above
        logger.debug("The list of PCI devices could not be read.", exc_info=True)
    return ''
