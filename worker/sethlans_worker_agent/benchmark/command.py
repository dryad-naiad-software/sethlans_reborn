# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender side of a benchmark run (BM-6): settings, reservation, command and the process itself.

The command is a job's: ``--factory-startup -b <scene>``, the thread cap for ``cpu`` only, the generated
settings script (the GPU device check applies, so a run never falls back to the CPU), ``-o``, ``-F PNG`` and
``-s 1 -e 2 -a``. ``use_persistent_data`` makes frame 2 reuse frame 1's scene sync, kernel load and BVH, so its
time is the render. A card renders ``GPU_SAMPLES`` and the CPU ``CPU_SAMPLES``.

Blender runs in its own process group; a worker shutdown or the timeout stops its whole process tree.
"""
import logging
import subprocess
import threading
import time
from typing import List, Optional, Tuple

import psutil

from sethlans_worker_agent import blender_failure, blender_process, blender_stop, config, env_cleanup
from sethlans_worker_agent.benchmark import BENCHMARK_TIMEOUT_SECONDS, CPU_KEY, CPU_SAMPLES, GPU_SAMPLES, RESOLUTION
from sethlans_worker_agent.blender_run import _stream_reader
from sethlans_worker_agent.blender_yield import terminate_process_tree
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER
from sethlans_worker_agent.capacity.profile import SlotReservation, cpu_threads_for_blender

logger = logging.getLogger(__name__)

POLL_SECONDS = 1.0
STOP_WAIT_SECONDS = 10
UNKILLABLE = 'unkillable'  # the stop reason of a Blender that is still alive after its tree was stopped
_clock = time.monotonic  # injectable (tests)


def settings_for(device_key: str) -> dict:
    """BM-6: the fixed settings, so devices compare; only the sample count differs for the CPU."""
    width, height = RESOLUTION
    return {'render.resolution_x': width, 'render.resolution_y': height, 'render.resolution_percentage': 100,
            'render.use_persistent_data': True,
            'cycles.samples': CPU_SAMPLES if device_key == CPU_KEY else GPU_SAMPLES,
            'cycles.use_adaptive_sampling': False, 'cycles.use_denoising': False}


def reservation_for(profile, device_key: str) -> SlotReservation:
    """A one-card (split) reservation for a card, even in combined mode: each card is measured alone."""
    if device_key == CPU_KEY:
        return SlotReservation(job_id=BENCH_OWNER, device_used='CPU', problem=profile.problem)
    return SlotReservation(job_id=BENCH_OWNER, device_used='GPU', card_keys=(device_key,), cards=profile.cards,
                           gpu_mode='split', ignored=profile.ignored, problem=profile.problem)


def command_for(exe: str, script_path: str, output_pattern: str, reservation, profile) -> List[str]:
    """The Blender command; ``--threads`` for the CPU run only (FR-14, FR-16), from the run's own profile."""
    command = [exe, '--factory-startup', '--disable-autoexec', '-b', str(config.BENCHMARK_BLEND_FILE_PATH)]
    if reservation.device_used == 'CPU':
        command.extend(['--threads', str(cpu_threads_for_blender(profile))])
    command.extend(blender_failure.python_script_args(script_path))
    command.extend(['-o', output_pattern, '-F', 'PNG', '-s', '1', '-e', '2', '-a'])
    return command


def _wait(process, stop: threading.Event) -> Tuple[int, Optional[str]]:
    """Wait for the process; stop its tree on a shutdown or after the timeout. Returns (exit code, reason)."""
    deadline = _clock() + BENCHMARK_TIMEOUT_SECONDS
    reason = None
    while reason is None:
        try:
            return process.wait(timeout=POLL_SECONDS), None
        except subprocess.TimeoutExpired:
            reason = 'stopped' if stop.is_set() else 'timeout' if _clock() >= deadline else None
    try:
        terminate_process_tree(process.pid)
        return process.wait(timeout=STOP_WAIT_SECONDS), reason
    except (subprocess.TimeoutExpired, OSError, psutil.Error):
        logger.critical("The benchmark's Blender (pid %s) did not exit after it was stopped.", process.pid)
        return -1, UNKILLABLE


def run_blender(command: List[str], cwd: str, stop: threading.Event) -> Tuple[int, str, str, Optional[str]]:
    """Run Blender in its own process group; returns (exit code, stdout, stderr, stop reason)."""
    process = blender_process.popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, encoding='utf-8', errors='surrogateescape',
        cwd=cwd, env=env_cleanup.clean_env_for_blender(str(config.BENCHMARK_BLEND_FILE_PATH)),
        **blender_stop.popen_group_kwargs())
    try:
        out, err = [], []
        readers = [threading.Thread(target=_stream_reader, args=(process.stdout, out), daemon=True),
                   threading.Thread(target=_stream_reader, args=(process.stderr, err), daemon=True)]
        for reader in readers:
            reader.start()
        code, reason = _wait(process, stop)
        for reader in readers:
            reader.join(timeout=10)
        return code, ''.join(out), ''.join(err), reason
    finally:
        if process.poll() is None:  # an error after the start must not leave Blender running
            try:
                terminate_process_tree(process.pid)
            except psutil.Error:
                logger.exception("Could not stop the benchmark's Blender (pid %s).", process.pid)
