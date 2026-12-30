# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Vulkan's list of graphics devices, and a card's number in it (UL-CARD-2, UL-CARD-3).

Unreal takes a graphics card by its number in that list and never says a PCI
address. The order is not PCI order and not that of any vendor's tool, and
software and integrated devices count, so the number is asked for again
before every start that opens a card.

``make(env, cwd)`` runs ``vulkan_map_child`` in **exactly** the environment of
the start it is for and checks every field of the answer: drivers and layers
run in that process, so what it says is not trusted. It takes at most
``LIMIT_SECONDS`` and ``MAX_BYTES`` (cut while reading) and never raises; a
list that is not whole and right is a ``problem``, logged as a warning when it
is not the last one again. A child stuck in a driver cannot be killed: it is
waited for ``KILL_WAIT_SECONDS``, then left (``stuck``). The child ends with the
worker (``blender_process.popen``), as every program the worker starts. It has a
session of its own: Ctrl+C or a signal to the worker's group must not end it
and look like a broken driver.

``find(vulkan_map, key, name)`` gives the one entry with the card's address, or
the reason why there is none. There is no second-best answer.
"""
import json
import logging
import os
import signal
import subprocess  # nosec B404 - list-form, shell=False
import sys
import threading
import time
from typing import Callable, Dict, List, Mapping, NamedTuple, Optional, Sequence, Tuple

from sethlans_worker_agent import blender_process
from sethlans_worker_agent.cards import vulkan_map_child
from sethlans_worker_agent.cards.identity import KEY_PREFIX, clean_name, key_address
from sethlans_worker_agent.gpu_memory.pci import format_pci

logger = logging.getLogger(__name__)

MAP_ARG = '--sethlans-vulkan-map'  # run_worker.VULKAN_MAP_ARG
LIMIT_SECONDS = 10.0
KILL_WAIT_SECONDS = 5.0
MAX_BYTES = 64 * 1024
MAX_NAME_CHARS = 256  # deviceName and driverInfo are 256 bytes in Vulkan
MAX_LIBRARY_CHARS = 100
MAX_DRIVERS_NAMED = 4
MAX_DRIVER_CHARS = 60
_READ_BYTES = 8192
_left: List[object] = []  # children that could not be ended; dropping one would warn and lose its exit
_said: Dict[str, str] = {}   # what was warned of last, until a check is right again

BUILT_IN = 1  # VK_PHYSICAL_DEVICE_TYPE_INTEGRATED_GPU
INCOMPATIBLE_DRIVER = -9  # VK_ERROR_INCOMPATIBLE_DRIVER
NO_LIBRARY = "there is no Vulkan on this computer (the library libvulkan.so.1 cannot be loaded)"
OLD_LIBRARY = "the Vulkan library of this computer is too old"
NO_DRIVER = "Vulkan finds no graphics driver on this computer"
NOT_READABLE = "the list of graphics devices is not in a form the worker knows"
FAILED = "the check of the graphics devices failed"


class VulkanDevice(NamedTuple):
    index: int                       # the number Unreal takes for -graphicsadapter
    key: Optional[str]               # card key ``pci:dddd:bb:dd.f``; None when the driver gives no address
    vendor_id: int                   # as Unreal logs them: 32 bits, more than a PCI id for a software device
    device_id: int
    type: int                        # VkPhysicalDeviceType
    name: str
    driver_id: int                   # VkDriverId; 0 when the driver does not say
    driver_version: int              # the raw number
    driver_info: str


class VulkanMap(NamedTuple):
    devices: Tuple[VulkanDevice, ...] = ()
    problem: str = ''                # why there is no list
    bundled: Tuple[str, ...] = ()    # libraries of the packaged worker that the drivers share
    stuck: bool = False              # the child could not be ended


class _Unreadable(ValueError):
    """The child's answer breaks a rule."""


def _warn(about: str, text: str) -> None:
    """A warning, or a debug line while it is the same as the last one: a missing card is asked for every minute."""
    logger.log(logging.DEBUG if _said.get(about) == text else logging.WARNING, "%s", text)
    _said[about] = text


def map_command() -> List[str]:
    """The child's argv: the packaged worker with its reserved argument, or ``python -I <file>``."""
    if getattr(sys, 'frozen', False):
        return [sys.executable, MAP_ARG]
    return [sys.executable, '-I', os.path.abspath(vulkan_map_child.__file__)]


# --- the answer ------------------------------------------------------------------------------

def _number(record: dict, name: str, limit: int = 0xFFFFFFFF) -> int:
    value = record.get(name)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= limit:
        raise _Unreadable(name)
    return value


def _text(record: dict, name: str) -> str:
    value = record.get(name)
    if not isinstance(value, str) or len(value) > MAX_NAME_CHARS:
        raise _Unreadable(name)
    return clean_name(value)


def _key(record: dict) -> Optional[str]:
    parts = record.get('pci', 0)
    if parts is None:
        return None
    address = format_pci(*parts) if isinstance(parts, list) and len(parts) == 4 else None
    if address is None:
        raise _Unreadable('pci')
    return KEY_PREFIX + address


def _device(position: int, record) -> VulkanDevice:
    if not isinstance(record, dict) or _number(record, 'index') != position:
        raise _Unreadable('index')
    return VulkanDevice(position, _key(record), _number(record, 'vendor_id'), _number(record, 'device_id'),
                        _number(record, 'type', 0x7FFFFFFF), _text(record, 'name'),
                        _number(record, 'driver_id', 0x7FFFFFFF), _number(record, 'driver_version'),
                        _text(record, 'driver_info'))


def _bundled(answer: dict) -> Tuple[str, ...]:
    names = answer.get('bundled')
    if not isinstance(names, list) or len(names) > vulkan_map_child.MAX_BUNDLED:
        raise _Unreadable('bundled')
    if not all(isinstance(name, str) and len(name) <= MAX_LIBRARY_CHARS for name in names):
        raise _Unreadable('bundled')
    return tuple(clean_name(name) for name in names)


def _error_text(answer: dict) -> str:
    """Plain words for an error of the child; its own words go to the log only."""
    word, call, result = answer.get('error'), answer.get('call'), answer.get('result')
    _warn('error', "The Vulkan check failed: " + ' '.join(
        ascii(str(value)[:vulkan_map_child.MAX_TEXT]) for value in (word, call, result, answer.get('text'))))
    if word == 'call' and isinstance(result, int):
        if call == 'vkCreateInstance' and result == INCOMPATIBLE_DRIVER:
            return NO_DRIVER
        return f"Vulkan could not list the graphics devices (error {max(-10**10, min(result, 10**10))})"
    return {'no_library': NO_LIBRARY, 'old_library': OLD_LIBRARY,
            'too_many': "Vulkan lists more graphics devices than the worker reads"}.get(str(word), FAILED)


def parse(data: bytes) -> VulkanMap:
    """The list in the child's one line, every field checked for its type and range."""
    try:
        answer = json.loads(data.decode('ascii'))
        if not isinstance(answer, dict) or answer.get('schema') != vulkan_map_child.SCHEMA:
            raise _Unreadable('schema')
        bundled = _bundled(answer)
        if 'error' in answer:
            return VulkanMap(problem=_error_text(answer), bundled=bundled)
        records = answer.get('devices')
        if not isinstance(records, list) or len(records) > vulkan_map_child.MAX_DEVICES:
            raise _Unreadable('devices')
        devices = tuple(_device(position, record) for position, record in enumerate(records))
    except (ValueError, RecursionError) as exc:  # _Unreadable, JSON and encoding errors are ValueErrors
        _warn('answer', f"The Vulkan check's answer cannot be used ({type(exc).__name__}: {ascii(str(exc)[:80])}).")
        return VulkanMap(problem=NOT_READABLE)
    return VulkanMap(devices, '' if devices else NO_DRIVER, bundled)


# --- the child -------------------------------------------------------------------------------

def _collect(stream, into: bytearray) -> None:
    """Read to the end or just past ``MAX_BYTES``."""
    try:
        while len(into) <= MAX_BYTES:
            piece = os.read(stream.fileno(), _READ_BYTES)
            if not piece:
                return
            into += piece
    except (OSError, ValueError) as exc:
        logger.debug("Reading the Vulkan check failed: %s", exc)


def _waited(process, seconds: float) -> bool:
    try:
        process.wait(timeout=max(0.0, seconds))
        return True
    except subprocess.TimeoutExpired:
        return False


def _exit_problem(code: int) -> str:
    if code >= 0:
        return f"the check of the graphics devices ended with code {code}"
    try:
        name = signal.Signals(-code).name
    except ValueError:
        name = str(-code)
    return f"a graphics driver crashed while its devices were listed ({name})"


def _finish(process, reader, data: bytearray, deadline: float, clock: Callable[[], float]) -> VulkanMap:
    reader.join(max(0.0, deadline - clock()))
    too_long = len(data) > MAX_BYTES
    if not too_long and not reader.is_alive() and _waited(process, deadline - clock()):
        return parse(bytes(data)) if process.returncode == 0 else VulkanMap(problem=_exit_problem(process.returncode))
    process.kill()
    problem = NOT_READABLE if too_long else f"the graphics drivers did not answer within {LIMIT_SECONDS:.0f} s"
    return VulkanMap(problem=problem, stuck=not _waited(process, KILL_WAIT_SECONDS))


def _read(process, deadline: float, clock: Callable[[], float]) -> VulkanMap:
    data = bytearray()
    reader = threading.Thread(target=_collect, args=(process.stdout, data), name='vulkan-map', daemon=True)
    try:
        reader.start()
    except Exception as exc:  # noqa: BLE001 - no thread to be had: never leave the child running
        _warn('start', f"The Vulkan check could not be read: {exc}")
        process.kill()
        process.stdout.close()
        return VulkanMap(problem=FAILED, stuck=not _waited(process, KILL_WAIT_SECONDS))
    found = _finish(process, reader, data, deadline, clock)
    if not found.stuck:
        reader.join(KILL_WAIT_SECONDS)  # the pipe closed with the process
        if not reader.is_alive():
            process.stdout.close()
    return found


def make(env: Mapping[str, str], cwd: str, command: Optional[Sequence[str]] = None,
         popen: Callable = blender_process.popen, clock: Callable[[], float] = time.monotonic) -> VulkanMap:
    """Vulkan's list now, as a start with the environment ``env`` sees it. The calling thread waits for the child."""
    deadline = clock() + LIMIT_SECONDS
    try:
        process = popen(list(command or map_command()), env=dict(env), cwd=str(cwd), stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)  # POSIX
    except Exception as exc:  # noqa: BLE001 - ``popen`` may have errors of its own; nothing runs then
        _warn('start', f"The Vulkan check could not be started: {exc}")
        return VulkanMap(problem=FAILED)
    found = _read(process, deadline, clock)
    if found.stuck:
        _left.append(process)
    if found.problem:
        _warn('list', f"No list of graphics devices from Vulkan: {found.problem}.")
    else:
        _said.clear()
    return found


# --- a card's entry --------------------------------------------------------------------------

def _missing(vulkan_map: VulkanMap, card: str) -> str:
    reason = f"Vulkan does not list {card}"
    if any(device.key is None for device in vulkan_map.devices):
        reason += "; a device it lists has no PCI address"
    if vulkan_map.bundled:
        reason += f". Libraries of the worker may be in its driver's way: {', '.join(vulkan_map.bundled)}"
    return reason


def _drivers(entries: List[VulkanDevice]) -> str:
    """The drivers that list one card, for a person who has to remove one of them."""
    names = dict.fromkeys(entry.driver_info[:MAX_DRIVER_CHARS] or f"driver {entry.driver_id}" for entry in entries)
    return ', '.join(list(names)[:MAX_DRIVERS_NAMED])


def find(vulkan_map: VulkanMap, key: str, name: str = '') -> Tuple[Optional[VulkanDevice], str]:
    """``(entry, '')`` when exactly one entry has the card's address, else ``(None, reason)``."""
    if vulkan_map.problem:
        return None, vulkan_map.problem
    card = f"{clean_name(name)} ({key})" if clean_name(name) else str(key)
    address = key_address(key)
    entries = [device for device in vulkan_map.devices if device.key and key_address(device.key) == address]
    if address is None or not entries:
        return None, _missing(vulkan_map, card)
    if len(entries) > 1:
        return None, f"Vulkan lists {card} {len(entries)} times (drivers: {_drivers(entries)})"
    return entries[0], ''
