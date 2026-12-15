# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's coarse benchmark gate (BM-18, RT-5's Blender term).

The worker gates each device itself (BM-10); the manager cannot know which
card a worker will reserve, so it only asks whether the worker holds a
current ``done`` row (BM-17) of **a** device the job's ``render_device``
can use: GPU a card key, CPU ``cpu``, ANY either.
"""

from ..constants import RenderDevice
from ..models import BenchmarkStatus, DeviceBenchmark
from .farm_speeds import CPU_KEY, is_current, live_devices

NO_BENCHMARKED_DEVICE = "This machine has no benchmarked device for this job yet."


def _usable(device_key, render_device):
    """Whether a job of ``render_device`` can run on the device ``device_key``."""
    if render_device == RenderDevice.CPU:
        return device_key == CPU_KEY
    if render_device == RenderDevice.GPU:
        return device_key != CPU_KEY
    return render_device == RenderDevice.ANY  # anything else: no device


def cleared_by_render_device(workers, render_devices):
    """``{render_device: {worker pk}}``: the workers with a current ``done`` row a job can use.

    One query for every worker and render device given; the rows are read unlocked.
    """
    workers = {worker.pk: worker for worker in workers}
    rows = DeviceBenchmark.objects.filter(worker__in=list(workers), status=BenchmarkStatus.DONE)
    lives = {}
    cleared = {render_device: set() for render_device in render_devices}
    for row in rows:
        worker = workers[row.worker_id]
        if worker.pk not in lives:
            lives[worker.pk] = live_devices(worker)
        live = lives[worker.pk]
        if not is_current(row, worker, live):
            continue
        for render_device in cleared:
            if _usable(row.device_key, render_device):
                cleared[render_device].add(worker.pk)
    return cleared


def workers_with_cleared_device(workers, render_device):
    """The pks of ``workers`` that hold a current ``done`` row of a device ``render_device`` can use."""
    return cleared_by_render_device(workers, [render_device])[render_device]


def has_cleared_device(worker, render_device):
    """Whether ``worker`` holds a current ``done`` row of a device ``render_device`` can use (BM-18)."""
    return worker.pk in workers_with_cleared_device([worker], render_device)
