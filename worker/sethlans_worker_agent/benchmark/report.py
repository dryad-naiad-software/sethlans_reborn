# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The benchmark report (BM-9): the body of ``POST heartbeat/benchmark/`` and what its answer means for the device.

The ``seconds`` of a ``cpu`` run are the second frame's time x ``CPU_SAMPLE_SCALE``; a card's are sent
unscaled. The scale is applied here, once, before the body is built, so the manager only ever sees the time
of ``GPU_SAMPLES`` samples.
"""
import logging
from typing import Optional

from sethlans_worker_agent import api_benchmark
from sethlans_worker_agent.benchmark import CPU_KEY, CPU_SAMPLE_SCALE, due

logger = logging.getLogger(__name__)

MIN_SECONDS, MAX_SECONDS = 0.05, 3600.0  # the manager's range
MAX_ERROR = 500


def reported_seconds(device_key: str, frame_seconds: float) -> float:
    """The figure to report: ``cpu`` scaled to the time of ``GPU_SAMPLES`` samples, rounded to the hundredth."""
    scale = CPU_SAMPLE_SCALE if device_key == CPU_KEY else 1
    return round(frame_seconds * scale, 2)


def build_body(device: dict, *, backend: str, blender_version: str, epoch: int, threads: Optional[int],
               seconds: Optional[float], error: str = '') -> dict:
    """The strict JSON body. ``seconds`` is the final figure (or None for a failed run)."""
    done = seconds is not None
    body = {'device_key': device['device_key'], 'identity': device['identity'],
            'settings_sig': device['settings_sig'], 'backend': backend, 'status': 'done' if done else 'failed',
            'seconds': seconds if done else None, 'blender_version': blender_version, 'epoch': epoch}
    if device['device_key'] == CPU_KEY:
        body['threads'] = threads
    if not done:
        body['error'] = (error or 'The benchmark failed.')[:MAX_ERROR]
    return body


def send(device: dict, body: dict, stop=None) -> str:
    """Post ``body`` and record what came of it for ``device`` (before its slot is released, BM-6 End).

    ``stop`` is the worker's shutdown event: the retries stop waiting once it is set.
    """
    result = api_benchmark.post_report(body, stop)
    if result.outcome != 'reported':
        logger.warning("The benchmark report of %s was not stored (%s %s): %s", device['device_key'], result.outcome,
                       result.status_code, result.detail)
    due.note_outcome(device, result.outcome, body.get('epoch'))
    return result.outcome
