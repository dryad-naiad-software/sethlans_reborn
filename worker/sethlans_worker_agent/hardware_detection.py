# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Detects and caches local hardware and software capabilities.

Responsibilities: GPU device detection via headless Blender subprocess,
GPU filtering to one preferred entry per physical card, CPU/GPU caching,
and gathering system information for worker registration.
"""

import logging
import platform
import socket
import threading
from collections import defaultdict

import psutil

from shared.blender_sources import current_platform_id
from shared.hostnames import clean_hostname
from shared.lan_address import primary_ipv4
from shared.version import get_version
from sethlans_worker_agent import gpu_probe
from sethlans_worker_agent.cpu_detection import get_cpu_name  # noqa: F401
from sethlans_worker_agent.gpu_select_helper import KNOWN_BACKENDS
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)

# --- Module-level constants ---
HOSTNAME = clean_hostname(socket.gethostname())


def current_ip_address():
    """This machine's LAN IPv4 address now, else ``127.0.0.1``.

    :func:`shared.lan_address.primary_ipv4` (#389), not a host name
    lookup: ``gethostbyname`` returns whichever address the OS lists
    first (a disconnected adapter's 169.254 address, or ``127.0.1.1`` on
    Debian), and on macOS it can block on mDNS (#122). No name lookup
    and no packet is sent. Read at each use, not once at import, so a
    worker started before its network is up reports the address it gets.
    """
    return primary_ipv4() or "127.0.0.1"


OS_INFO = f"{platform.system()} {platform.release()}"

# --- Module-level caches ---
_gpu_devices_cache = None
_gpu_details_cache = None
_gpu_details_blender_exe = None  # Blender that filled _gpu_details_cache (#239 drift check)
_gpu_details_lock = threading.Lock()  # first fill of the two above, and later executable changes (#253)
_cpu_thread_count_cache = None
_no_blender_logged = False  # guarded by _gpu_details_lock

MAX_DETECTION_ATTEMPTS = 3  # Blender runs of one first detection (#255)


def _filter_preferred_gpus(devices):
    """
    Filters a raw list of Blender devices to one preferred entry per physical card.

    - Groups devices by a physical identifier.
    - For each physical card, it selects the best backend:
      - Prefers 'OPTIX' for NVIDIA cards with 'RTX' in the name.
      - Prefers 'CUDA' for all other NVIDIA cards.
      - Falls back to a default preference list for non-NVIDIA cards.

    Args:
        devices (list): The raw list of device dictionaries from Blender.

    Returns:
        list: A filtered and sorted list containing one device dictionary
              per physical GPU.
    """
    physical_gpus = defaultdict(list)
    for device in devices:
        device_id_str = device.get('id', '')
        # The true physical ID is the base ID before the optional _OptiX suffix
        physical_id = device_id_str.removesuffix('_OptiX')
        physical_gpus[physical_id].append(device)

    preferred_devices = []
    for physical_id, device_options in physical_gpus.items():
        if not device_options:
            continue

        device_name = device_options[0].get('name', '').upper()
        available_backends = {d['type'] for d in device_options}
        best_option = (_nvidia_choice(device_name, device_options, available_backends)
                       if 'NVIDIA' in device_name else None)

        # Fallback for non-NVIDIA cards (e.g., AMD, Intel) or if the above logic somehow fails
        if not best_option:
            for backend in KNOWN_BACKENDS:
                if backend in available_backends:
                    best_option = next((d for d in device_options if d['type'] == backend), None)
                    if best_option:
                        break

        if best_option:
            preferred_devices.append(best_option)

    # Sort by the Blender device index to maintain a stable order
    return sorted(preferred_devices, key=lambda d: d['index'])


def _nvidia_choice(device_name, device_options, available_backends):
    """OptiX for an RTX card that offers it, else CUDA when offered, else None."""
    if 'RTX' in device_name and 'OPTIX' in available_backends:
        choice = next((d for d in device_options if d['type'] == 'OPTIX'), None)
        if choice:
            return choice
    # Non-RTX cards, or OptiX not available
    if 'CUDA' in available_backends:
        return next((d for d in device_options if d['type'] == 'CUDA'), None)
    return None


def _attempts(installed):
    """The ``(version, executable)`` to try in turn, newest first.

    With fewer versions than attempts the newest gets a second try, after the
    others, so a short-lived failure is covered with one version too.
    """
    tries = installed[:MAX_DETECTION_ATTEMPTS]
    return tries if len(tries) == MAX_DETECTION_ATTEMPTS else tries + tries[:1]


def _stopping():
    from sethlans_worker_agent.agent_shutdown import _shutdown_event  # lazy: agent_shutdown loads the web UI
    return _shutdown_event.is_set()


def _detect_with(installed):
    """``(executable, raw devices)`` of the first attempt that works; ``(None, None)`` when all failed (#255).

    No further attempt is started once the worker is stopping: each can take 90 s.
    """
    tries = _attempts(installed)
    error = None
    for number, (version, executable) in enumerate(tries, 1):
        if error is not None and _stopping():
            return None, None
        try:
            return executable, gpu_probe.detect(executable)
        except gpu_probe.GpuDetectionError as exc:
            error = exc
            logger.warning("GPU detection with Blender %s failed (attempt %d of %d): %s.",
                           version, number, len(tries), exc)
    logger.error("None of the Blender versions tried could list the GPUs (%s). The worker shows no GPUs until it is "
                 "restarted; when graphics cards are chosen for rendering, the periodic card check keeps trying and "
                 "uses them once a detection works.", error, exc_info=error)
    return None, None


def get_gpu_device_details(wait=True):
    """Detect the GPUs once and return the physical ones (cached; [] when every attempt failed).

    Each record has the card's ``name``, preferred backend ``type``, Blender
    device ``id`` and ``index``. The first fill is serialized under
    ``_gpu_details_lock``: a second caller (the agent loop and the web UI
    status thread can both get here first) waits for the running detection
    instead of starting its own, so the list and the Blender that produced
    it always come from one detection and a filled cache is never replaced.
    Without an installed Blender nothing is cached and the next call retries.
    With ``wait=False`` a call while a detection runs answers ``[]`` at once (#708).
    The lock is held only here and in ``capacity.drift`` when it adopts a new
    detection executable, never with a worker lock held; while it is held only
    ``tool_manager._download_lock`` (a leaf, in ``usable_blenders``) is taken.
    """
    if _gpu_details_cache is not None:
        return _gpu_details_cache
    if not _gpu_details_lock.acquire(blocking=wait):
        return []
    try:
        if _gpu_details_cache is None:
            _fill_gpu_details_cache()
        return _gpu_details_cache if _gpu_details_cache is not None else []
    finally:
        _gpu_details_lock.release()


def _fill_gpu_details_cache():
    """Detect the GPUs and cache the list with its Blender; caller holds the lock."""
    global _gpu_details_cache, _gpu_details_blender_exe, _no_blender_logged
    installed = tool_manager_instance.usable_blenders()
    if not installed:
        # Said once: the worker page and the tray ask every 5 s (#708).
        logger.log(logging.DEBUG if _no_blender_logged else logging.INFO,
                   "Cannot detect GPUs yet: no Blender executable available.")
        _no_blender_logged = True
        return  # Don't cache: retry after Blender is downloaded

    blender_exe, raw_devices = _detect_with(installed)
    if blender_exe is None:
        _gpu_details_cache = []  # cached as "no GPUs" so callers queued on the lock do not repeat the attempts
        return
    preferred_devices = _filter_preferred_gpus(raw_devices)

    logger.info("Detected %d logical devices, filtered to %d preferred.", len(raw_devices), len(preferred_devices))
    if preferred_devices:
        logger.info(f"Physical GPU detection complete. Found {len(preferred_devices)} physical GPUs.")
    for i, device in enumerate(preferred_devices):
        logger.info(f"  - [Physical GPU {i}] Name: {device.get('name', 'N/A')} | Preferred Backend: "
                    f"{device.get('type', 'N/A')} | Blender Device ID: {device.get('id', 'N/A')}")
    # Executable first: a reader on the unlocked fast path never sees a list without it.
    _gpu_details_blender_exe = blender_exe
    _gpu_details_cache = preferred_devices


def detect_gpu_devices():
    """
    Detects available Cycles GPU rendering backends (e.g., CUDA, OPTIX).

    This function is a lightweight wrapper around `get_gpu_device_details`.
    It calls the more detailed detection function and then extracts the unique
    set of device types (backends) from the results. The result is cached.

    Returns:
        list: A list of unique strings for the detected GPU backends.
    """
    global _gpu_devices_cache
    if _gpu_devices_cache is not None:
        return _gpu_devices_cache

    preferred_gpus = get_gpu_device_details()

    if preferred_gpus:
        unique_backends = sorted(list(set(device['type'] for device in preferred_gpus)))
        _gpu_devices_cache = unique_backends
    elif _gpu_details_cache is not None:
        # A detection finished without GPUs — cache the empty result
        _gpu_devices_cache = []
    else:
        # No Blender yet — don't cache, retry after download
        return []

    logger.info(f"Detected and cached GPU backends: {_gpu_devices_cache if _gpu_devices_cache else 'None'}")
    return _gpu_devices_cache


def get_cpu_thread_count():
    """
    Gets the number of logical CPU processors (threads) and caches the result.

    Returns:
        int: The total number of threads available on the system.
    """
    global _cpu_thread_count_cache
    if _cpu_thread_count_cache is not None:
        return _cpu_thread_count_cache

    try:
        count = psutil.cpu_count()
        logger.info(f"Detected {count} logical CPU cores (threads).")
        _cpu_thread_count_cache = count
        return count
    except Exception as e:
        logger.error(f"Could not determine CPU thread count. Falling back to 1. Error: {e}")
        _cpu_thread_count_cache = 1
        return 1


def get_system_info():
    """
    Gathers a snapshot of the worker's system information.

    Returns:
        dict: A dictionary containing the hostname, IP, OS, and available tools,
              now including detailed GPU information.
    """
    available_blenders = tool_manager_instance.scan_for_local_blenders()
    gpu_devices = detect_gpu_devices()
    gpu_details = get_gpu_device_details()

    return {
        "hostname": HOSTNAME,
        "ip_address": current_ip_address(),
        "os": OS_INFO,
        "cpu_name": get_cpu_name(),
        "software_version": get_version(),  # FR-VC-2: the manager compares it with its own
        "blender_platform": current_platform_id(),  # the build the manager keeps for this worker (BS-WK-8)
        "available_tools": {
            "blender": [v['version'] for v in available_blenders],
            "gpu_devices": gpu_devices,
            "gpu_devices_details": gpu_details
        }
    }
