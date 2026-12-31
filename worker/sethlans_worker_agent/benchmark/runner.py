# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One benchmark run (BM-6, BM-7): Blender renders frames 1 and 2 of the packaged scene on one device, and the
second frame's time is the result.

The Blender process is ``command``'s. The CPU's time is scaled in ``report``.

The run is its own thread (the caller registers it for shutdown). The device was held by the caller
(``capacity.bench_hold``); the thread ends by recording and sending the report first and releasing the slot
after, so the next pass can never see the device free and not yet recorded (BM-6 End). A worker shutdown stops
Blender's process tree and sends nothing; so does the timeout, but that one is a failed run and is sent.
"""
import logging
import os
import re
import shutil
import tempfile
import threading
from dataclasses import dataclass
from typing import Callable, Optional

from sethlans_worker_agent import blender_failure, config, own_load, poll_wake
from sethlans_worker_agent.benchmark import BENCHMARK_TIMEOUT_SECONDS, BLEND_SHA256, CPU_KEY, command, due, report
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER
from sethlans_worker_agent.capacity.profile import cpu_threads_for_blender
from sethlans_worker_agent.render_script import generate_render_config_script
from sethlans_worker_agent.tool_manager import tool_manager_instance
from sethlans_worker_agent.utils.file_hasher import calculate_file_sha256
from sethlans_worker_agent.utils.render_time_parser import parse_frame_times

logger = logging.getLogger(__name__)

HASH_MISMATCH = "The benchmark scene file does not match its pinned SHA-256; it was not run."
SCENE_MISSING = "The benchmark scene is missing; it was not run."
_state_lock = threading.Lock()
_running = False


@dataclass
class Run:
    capacity: object
    device: dict
    profile: object
    exe: str
    version: str
    epoch: int
    shutdown_event: threading.Event


@dataclass
class Measurement:
    seconds: Optional[float] = None  # the figure to report, None when the run failed
    error: str = ''
    cut_short: bool = False          # a worker shutdown stopped it: nothing is reported
    stuck: bool = False              # Blender could not be stopped: its device stays held


def running() -> bool:
    with _state_lock:
        return _running


def _set_running(value: bool) -> None:
    global _running
    with _state_lock:
        _running = value


def evaluate(device_key: str, code: int, stdout: str, stderr: str) -> Measurement:
    """BM-7: the second frame's time, or the failure text."""
    if code != 0:
        blender_failure.request_recheck_if_check_failed(code, stderr)
        return Measurement(error=blender_failure.describe_blender_failure(code, stderr, stdout))
    times = parse_frame_times(stdout)
    if len(times) < 2:
        errors = [line.strip() for line in stdout.splitlines() if 'Error:' in line]
        return Measurement(error=f"Blender printed {len(times)} frame time(s); two were expected."
                           + (f" {errors[-1]}" if errors else ''))
    seconds = report.reported_seconds(device_key, times[1])
    if not report.MIN_SECONDS <= seconds <= report.MAX_SECONDS:
        return Measurement(error=f"The measured time ({seconds} s) is outside the range the manager takes.")
    return Measurement(seconds=seconds)


def _work_dir(device_key: str) -> str:
    return str(config.WORKER_TEMP_DIR / 'benchmark' / re.sub(r'[^A-Za-z0-9_.-]', '_', device_key))


def measure(run: Run) -> Measurement:
    """Check the scene, write the settings script, run Blender, read its time."""
    key = run.device['device_key']
    if run.shutdown_event.is_set():
        return Measurement(cut_short=True)
    if not os.path.isfile(config.BENCHMARK_BLEND_FILE_PATH):
        return Measurement(error=SCENE_MISSING)
    if calculate_file_sha256(config.BENCHMARK_BLEND_FILE_PATH) != BLEND_SHA256:
        return Measurement(error=HASH_MISMATCH)
    work_dir, script_path = _work_dir(key), None
    try:
        os.makedirs(work_dir, exist_ok=True)
        os.makedirs(config.WORKER_TEMP_DIR, exist_ok=True)
        reservation = command.reservation_for(run.profile, key)
        script = generate_render_config_script(BENCH_OWNER, 'CYCLES', 'CPU' if key == CPU_KEY else 'GPU',
                                               command.settings_for(key), reservation=reservation)
        with tempfile.NamedTemporaryFile('w', encoding='utf-8', suffix='.py', delete=False,
                                         dir=config.WORKER_TEMP_DIR) as handle:
            handle.write(script)
            script_path = handle.name
        argv = command.command_for(run.exe, script_path, os.path.join(work_dir, 'frame_####'), reservation, run.profile)
        logger.info("Benchmark of %s: %s", key, ' '.join(argv))
        code, stdout, stderr, reason = command.run_blender(argv, work_dir, run.shutdown_event)
    except (ValueError, OSError) as exc:
        return Measurement(error=f"The benchmark could not be run: {exc}")
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        if script_path and os.path.exists(script_path):
            os.remove(script_path)
    if reason == command.UNKILLABLE:
        return Measurement(cut_short=True, stuck=True)
    if reason == 'stopped':
        return Measurement(cut_short=True)
    if reason == 'timeout':
        return Measurement(error=f"The benchmark did not finish within {BENCHMARK_TIMEOUT_SECONDS} s.")
    return evaluate(key, code, stdout, stderr)


def _threads(run: Run) -> Optional[int]:
    return cpu_threads_for_blender(run.profile) if run.device['device_key'] == CPU_KEY else None


def _report(run: Run, result: Measurement) -> None:
    """Build and send the report and record what came of it (or that nothing was sent)."""
    if result.cut_short:
        due.note_outcome(run.device, 'dropped')
        return
    key = run.device['device_key']
    backend = 'CPU' if key == CPU_KEY else next((card.backend for card in run.profile.cards if card.key == key), 'unknown')
    body = report.build_body(run.device, backend=backend, blender_version=run.version, epoch=run.epoch,
                             threads=_threads(run), seconds=result.seconds, error=result.error)
    logger.info("Benchmark of %s: %s", key, f"{result.seconds} s" if result.seconds is not None else result.error)
    report.send(run.device, body, run.shutdown_event)


@own_load.rendering()
def _thread_main(run: Run, release_version: Callable[[], None]) -> None:
    recorded, stuck = False, False
    try:
        try:
            result = measure(run)
            stuck = result.stuck
            _report(run, result)
            recorded = True
        except Exception:  # noqa: BLE001 - a crashed run must still end properly
            logger.exception("The benchmark of %s crashed.", run.device['device_key'])
        finally:
            if not recorded:
                due.note_outcome(run.device, 'unsent')
    finally:
        try:
            if stuck:  # Blender is still alive: its device stays held and nothing else runs (BM-6)
                due.set_stuck()
            else:
                run.capacity.release_slot(BENCH_OWNER)
                release_version()
        finally:
            _set_running(False)
            poll_wake.wake()


def start(run: Run) -> threading.Thread:
    """Start the run's thread; the caller holds the device and registers the thread for shutdown."""
    due.mark_started(run.device)
    tool_manager_instance.acquire_version(run.version)
    _set_running(True)
    thread = threading.Thread(target=_thread_main, args=(run, lambda: tool_manager_instance.release_version(run.version)),
                              name=f"benchmark-{run.device['device_key']}")
    try:
        thread.start()
    except Exception:
        _set_running(False)
        tool_manager_instance.release_version(run.version)
        due.note_outcome(run.device, 'unsent')  # not tried again for 10 min
        raise
    return thread
