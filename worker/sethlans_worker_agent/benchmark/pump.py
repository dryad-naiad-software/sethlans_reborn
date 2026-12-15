# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The benchmark step of one main-loop pass (BM-4, BM-5, BM-3a).

``step`` runs after the skip checks (a paused, pending, disabled, out-of-hours or in-use worker starts no
benchmark, as it claims no job) and before the capacity gate, because a device that has not passed reports
no free Blender slot. It refreshes the gate from the stored rows, and when devices are due it starts the
first one that is free, one at a time (cards in PCI address order, then ``cpu``).

It returns ``(hold_claims, thread)``: claims of both renderers wait while a device is due and not parked, or
a benchmark runs; a parked device (BM-3a) holds nothing back, so one device that can never start does not
stop the worker. Nothing starts before an answer carried the epoch (there is no worker row to report to).
"""
import logging
import threading
import time
from typing import List, Optional, Tuple

from sethlans_worker_agent import api_benchmark, job_processor
from sethlans_worker_agent.benchmark import devices as live_devices, due, runner
from sethlans_worker_agent.capacity import bench_hold
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)

VERSION_TTL_SECONDS = 60.0
RETRY_SECONDS = 10.0
RETAINED = 'a render that would not stop holds it until the worker restarts'
REFUSED = 'the manager refused its report; it is tried again after a restart or a settings change'
NO_IDENTITY = 'it has no usable identity (no vendor and device id, or a CPU name the manager would not store)'
STUCK = 'benchmark Blender could not be stopped; restart the worker'
NO_VERSION = "the manager's default Blender version is not installed"
_clock = time.monotonic  # injectable (tests)
_version_cache = (None, float('-inf'))  # (version, asked at)
_logged: set = set()


def _default_version() -> Optional[str]:
    """The manager's default Blender version, asked at most once a minute (every 10 s while it is unknown)."""
    global _version_cache
    version, asked = _version_cache
    if _clock() - asked >= (VERSION_TTL_SECONDS if version else RETRY_SECONDS):
        version = api_benchmark.get_default_version()
        _version_cache = (version, _clock())
    return version


def _park_reason(capacity, device: dict, installed: bool) -> Optional[str]:
    if not device['identity']:
        return NO_IDENTITY
    if due.is_parked_4xx(device):
        return REFUSED
    if bench_hold.retained_blocks(capacity, device['device_key']):
        return RETAINED
    return None if installed else NO_VERSION


def _log_parked(device: dict, reason: str) -> None:
    mark = (reason, device['device_key'])
    if mark not in _logged:
        _logged.add(mark)
        logger.warning("The benchmark of %s is not run: %s.", device['device_key'], reason)


def _start(capacity, device, profile, version, exe, shutdown_event) -> Optional[threading.Thread]:
    run = runner.Run(capacity=capacity, device=device, profile=profile, exe=exe, version=version,
                     epoch=due.epoch(), shutdown_event=shutdown_event)
    try:
        return runner.start(run)
    except Exception:  # noqa: BLE001 - give the device back
        logger.exception("The benchmark of %s could not be started.", device['device_key'])
        capacity.release_slot(bench_hold.BENCH_OWNER)
        return None


def step(shutdown_event: threading.Event) -> Tuple[bool, Optional[threading.Thread]]:
    capacity = job_processor.get_worker_capacity()
    if capacity is None or due.epoch() is None:
        return False, None
    profile = capacity.profile
    devices = live_devices.live_devices(profile)
    capacity.set_cleared(due.settings_signature(profile), due.cleared_keys(devices))
    if runner.running():
        return True, None
    # after the running check: the run sets the stuck flag before it stops running, so a pass that sees it idle sees it
    if due.is_stuck():  # a Blender that would not stop holds its device: nothing more runs until a restart
        due.set_parked([{'device_key': device['device_key'], 'reason': STUCK} for device in devices])
        return False, None
    pending = due.due_devices(devices)
    if not pending:
        due.set_parked([])
        return False, None
    version = _default_version()
    exe = tool_manager_instance.get_blender_executable_path(version) if version else None
    parked: List[dict] = []
    runnable: List[dict] = []
    for device in pending:
        reason = _park_reason(capacity, device, exe is not None)
        if reason:
            parked.append({'device_key': device['device_key'], 'reason': reason})
            _log_parked(device, reason)
        else:
            runnable.append(device)
    due.set_parked(parked)
    for device in runnable:  # one at a time: the first that is free
        if bench_hold.hold(capacity, device['device_key']) is not None:
            return True, _start(capacity, device, profile, version, exe, shutdown_event)
    return bool(runnable), None


def reset_for_tests() -> None:
    global _version_cache
    _version_cache = (None, float('-inf'))
    _logged.clear()
