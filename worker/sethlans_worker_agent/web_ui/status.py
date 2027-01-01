# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Status snapshot assembly for the worker web UI.

Reads from job_processor, system_monitor, blender_executor, and config
to build a JSON-serializable status dict. Each lock is acquired and
released independently (never nested) following the lock ordering
convention documented in job_processor.py:
    WorkerCapacity._lock < _active_jobs_lock < _recent_jobs_lock
"""

import logging

from shared.log_masking import mask

from sethlans_worker_agent import (
    blender_executor, config, hardware_detection, job_processor, runtime_state, unreal_bridge)
from sethlans_worker_agent.benchmark import due as benchmark_due
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER
from sethlans_worker_agent.cards.identity import blender_key, blender_name
from sethlans_worker_agent.web_ui import worker_view
from sethlans_worker_agent.web_ui.auth import is_password_configured
from sethlans_worker_agent.hardware_detection import (
    HOSTNAME, OS_INFO, current_ip_address,
    get_gpu_device_details, get_cpu_thread_count,
)
from sethlans_worker_agent import system_monitor
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)


def _gpu_allocation_labels(raw):
    """Return the GPU slot owners with string keys, ready for JSON.

    A negative owner is a slot kept until restart for job ``-owner - 1``,
    whose render process could not be stopped (capacity ``retain_slots``);
    it is shown under that job's id instead of as a negative number. The
    benchmark's own owner (BM-6) is shown as "benchmark".
    """
    return {
        str(k): 'benchmark' if v == BENCH_OWNER else v if v >= 0 else f"{-v - 1} (held until restart)"
        for k, v in raw.items()
    }


def _open_worker_fields():
    """The ``worker`` keys anybody on the network may read: nothing that names the machine, its work or its owner."""
    return {
        'boot_id': runtime_state.worker_boot_id,  # as /api/health/: another one after a restart
        'registration_status': 'registered' if system_monitor.WORKER_ID else 'pending',
        'paused': job_processor.is_paused(),
        'manager_answers': system_monitor.heartbeat_answered(),
        'password_configured': is_password_configured(),
        **worker_view.open_fields(),  # the manager state and its sentence
    }


def get_public_snapshot():
    """What a visitor from another computer gets without the page password (``web_ui.access``).

    A list of its own, so a key added to the full snapshot never gets here by itself.
    """
    return {
        'locked': True,
        'worker': _open_worker_fields(),
        'rendering': len(job_processor.get_active_jobs_snapshot()),
    }


def get_status_snapshot():
    """
    Build a JSON-serializable snapshot of the worker's current state.

    For a visitor with the page password or on this same computer only
    (``web_ui.access``); everybody else gets ``get_public_snapshot``, whose
    keys are all in here too.

    Acquires each lock independently to avoid deadlocks. No nested locking.

    Asked every 5 s by the page (``static/status.js``) and by the tray of
    the same computer (``shared.tray.worker_poller``, #708), which reads
    only ``rendering``, and ``paused``, ``manager_state`` and ``boot_id``
    of ``worker``: keys of the public part.
    Probes that only ask whether the worker is up (Docker HEALTHCHECK, the
    launcher's health probe, monitoring) MUST use ``GET /api/health/`` instead --
    that endpoint returns a tiny envelope (``boot_id``, ``worker_id``,
    ``version``) with the same shape as the manager's ``/api/health/``.

    Returns:
        dict: Status data suitable for JSON serialization.
    """
    # --- Read WORKER_ID ---
    # Access WORKER_ID via module attribute at call time, not import time,
    # so we see the current value after register_with_manager() updates it.
    # Safe on CPython: the GIL makes simple attribute reads of immutable
    # types atomic.
    worker_id = system_monitor.WORKER_ID

    # --- GPU allocation (acquires WorkerCapacity._lock, then releases) ---
    gpu_allocation_raw = job_processor.get_gpu_assignment_snapshot()
    # Convert int keys to strings for JSON serialization
    gpu_allocation = _gpu_allocation_labels(gpu_allocation_raw)

    # --- Active jobs (acquires _active_jobs_lock, then releases) ---
    active_jobs_raw = job_processor.get_active_jobs_snapshot()

    # --- Recent jobs (acquires _recent_jobs_lock, then releases) ---
    recent_jobs = job_processor.get_recent_jobs_snapshot()

    # --- Enrich active jobs with last Blender output line ---
    active_jobs = []
    for job_id, info in active_jobs_raw.items():
        entry = dict(info)
        entry['last_output_line'] = mask(blender_executor.get_last_output_line(job_id) or '') or None
        active_jobs.append(entry)

    # --- Hardware info (cached). The first request may run the GPU detection; while one runs the others
    # do not wait for it, so repeated asks cannot take up all of the page's threads (#708).
    gpu_details = get_gpu_device_details(wait=False)
    gpu_list = []
    for gpu in gpu_details:
        gpu_list.append({
            'key': blender_key(gpu.get('id')),  # tells two cards of one name apart (#893)
            'name': blender_name(gpu.get('name')) or 'Unknown',
            'type': gpu.get('type', 'Unknown'),
        })

    cpu_threads = get_cpu_thread_count()

    # --- Installed Blender versions (no sensitive paths) ---
    installed_blenders = tool_manager_instance.scan_for_local_blenders()
    tool_versions = [v['version'] for v in installed_blenders]

    capacity = job_processor.get_worker_capacity()
    profile = capacity.profile if capacity is not None else None

    return {
        'locked': False,
        'worker': {
            **_open_worker_fields(),
            'hostname': HOSTNAME,
            'ip_address': current_ip_address(),
            'os': OS_INFO,
            'worker_id': worker_id,
            'manager_url': config.MANAGER_API_URL,
            **worker_view.fields(),  # name, renaming_to, name_result, manager state, verify code
        },
        'hardware': {
            'gpus': gpu_list,
            # True once a detection finished: the list above is then the cached one, also when it is empty.
            'gpus_known': gpu_details is hardware_detection._gpu_details_cache,
            'cpu_threads': cpu_threads,
        },
        'config': {
            'polling_interval': config.JOB_POLLING_INTERVAL_SECONDS,
            'heartbeat_interval': config.HEARTBEAT_INTERVAL_SECONDS,
            # The compute choice in effect (the capacity profile); None before it is built.
            'compute_method': profile.method if profile is not None else None,
            'gpu_mode': profile.gpu_mode if profile is not None else None,
        },
        'rendering': len(active_jobs),
        'active_jobs': active_jobs,
        'gpu_allocation': gpu_allocation,
        'recent_jobs': recent_jobs,
        'tools': tool_versions,
        'unreal_setting_note': unreal_bridge.setting_note(),  # '' or the setting that keeps Unreal off
        'unreal_share_note': unreal_bridge.share_note(),  # '' or why the project share cannot be used (names no local folder)
        'unreal_notes': unreal_bridge.page_notes(),  # why Unreal is off, the share, refused projects, old drivers (Linux)
        'benchmark_parked': benchmark_due.parked_snapshot(),  # BM-3a: devices due but not run, with the reason
    }
