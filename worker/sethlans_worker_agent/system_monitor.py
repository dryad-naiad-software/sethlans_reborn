# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Handles system monitoring and communication between the worker and manager.

This module is responsible for:
- Registering the worker with the central manager via an authenticated heartbeat.
- Sending periodic heartbeats to maintain a live connection.
- Triggering version synchronization based on heartbeat responses.

Enrollment happens before this (``enrollment_start`` /
``setup_cli.enroll``). By the time ``register_with_manager()`` is
called the worker already holds an API token, so this module only
exercises the authenticated heartbeat path.
"""

import logging

from sethlans_worker_agent import config
from sethlans_worker_agent import api_handler
from sethlans_worker_agent import blender_wait, boot_id, unreal_bridge
from sethlans_worker_agent import version_sync
from sethlans_worker_agent import heartbeat_hooks
from sethlans_worker_agent.cards import choice as card_choice
from sethlans_worker_agent.cards import payload as card_payload
from sethlans_worker_agent.cards import remote as card_remote
from sethlans_worker_agent.tool_manager import tool_manager_instance

# Re-export hardware detection functions for backward compatibility
from sethlans_worker_agent.hardware_detection import (  # noqa: F401
    detect_gpu_devices,
    get_gpu_device_details,
    get_cpu_name,
    get_cpu_thread_count,
    get_system_info,
    _filter_preferred_gpus,
    HOSTNAME,
    OS_INFO,
    current_ip_address,
)

logger = logging.getLogger(__name__)

# --- Module-level state ---
WORKER_ID = None

# Tracks whether all required versions are installed and the worker
# is ready to poll for jobs. Set after successful registration download.
_versions_ready = False

# #400, main loop thread only: the Blender versions in the last heartbeat the manager answered (what
# its claim check accepts; kept when a later heartbeat goes unanswered), and whether the last one was.
_answered_blenders = frozenset()
_last_heartbeat_answered = False


def _get_ui_cert_fingerprint():
    """Return the worker UI TLS cert fingerprint, or '' if unavailable."""
    from sethlans_worker_agent import tls_setup
    return tls_setup.get_ui_cert_fingerprint() or ''


def _is_loopback(addr):
    """Check if an address is a loopback address."""
    return addr in ('127.0.0.1', 'localhost', '::1')


def _get_ui_url():
    """
    Build the UI URL for heartbeat payloads.

    Returns None only if UI is disabled. Uses the worker's IP address
    so the manager UI can link to the worker dashboard, and the port of
    the page's HTTPS front end, which is ``UI_PORT`` unless
    ``caddy_public_tls_port`` names another.
    """
    if not config.UI_ENABLED:
        return None
    if config.UI_BIND_ADDRESS in ('0.0.0.0', '127.0.0.1', 'localhost', '::1'):
        ui_host = current_ip_address()
    else:
        ui_host = config.UI_BIND_ADDRESS
    return f"https://{ui_host}:{config.CADDY_PUBLIC_TLS_PORT}"


def _add_unreal_payload(payload):
    """Add ``unreal_capabilities`` and, when available, ``gpu_memory`` (FR-WD-8).

    Both come through the guarded bridge, which never raises.
    ``gpu_memory`` is omitted while Unreal is disabled (NF-6) or no
    reading exists.
    """
    payload['unreal_capabilities'] = unreal_bridge.snapshot()
    gpu_memory = unreal_bridge.gpu_memory_payload()
    if gpu_memory is not None:
        payload['gpu_memory'] = gpu_memory


def _add_active_job_ids(payload):
    """Add ``active_job_ids`` (FR-RT-17): claimed jobs not yet finished.

    Sent whether Unreal is enabled or not. On any failure the key is
    omitted (the manager then reconciles nothing) rather than sending a
    list that could look like "running nothing".
    """
    try:
        from sethlans_worker_agent import job_processor  # circular at import time
        payload['active_job_ids'] = sorted(job_processor.get_unfinished_job_ids())
    except Exception:
        logger.exception("Could not list unfinished jobs for the heartbeat.")


def _note_reported(payload, answered):
    """Remember what this heartbeat told the manager about Blender (#400)."""
    global _answered_blenders, _last_heartbeat_answered
    _last_heartbeat_answered = answered
    blenders = (payload.get('available_tools') or {}).get('blender')
    if answered and blenders is not None:
        _answered_blenders = frozenset(blenders)


def reported_blender_versions():
    """The Blender versions the manager's claim check accepts: the last answered heartbeat's (#400).

    The poll advertises only installed versions in this set, so it never offers a job whose claim
    would be refused. Empty before the first answered heartbeat.
    """
    return _answered_blenders


def report_new_installs(is_busy=False, active_jobs=None, hold=None):
    """Send a heartbeat now when an installed Blender is not yet known to the manager (#400).

    The poll leaves such a version out (``reported_blender_versions``), so an install in this loop
    pass (version sync after the heartbeat, or a queued download) would wait a pass for its jobs;
    this resend lets this pass's poll offer it. Nothing is sent when the last heartbeat got no
    answer: the next pass's heartbeat carries the list. Returns True when the heartbeat was sent.
    """
    if not WORKER_ID or not _last_heartbeat_answered:
        return False
    new = {b['version'] for b in tool_manager_instance.scan_for_local_blenders()} - _answered_blenders
    if not new:
        return False
    logger.info(f"Telling the manager about newly installed Blender {', '.join(sorted(new))} before polling.")
    send_heartbeat(is_busy=is_busy, active_jobs=active_jobs, hold=hold)
    return True


def _process_heartbeat_versions(response_data, is_busy=False, active_jobs=None):
    """
    Process version requirements from a heartbeat response.

    Downloads missing versions and cleans up unrequired ones.
    When is_busy is True, downloads are queued for later (P2-F6).

    Returns True if at least one required version is installed.
    """
    global _versions_ready
    if active_jobs is None:
        active_jobs = {}

    ready = version_sync.sync_versions(response_data, is_busy, active_jobs)
    _versions_ready = ready
    return ready


def _log_versions_not_ready():
    """Say why registration found no required Blender version installed (#329).

    While the manager is still fetching a build, that is the normal first
    start (BS-WK-10): INFO. Otherwise an install really failed: ERROR.
    """
    waiting = blender_wait.waiting_versions()
    if waiting:
        logger.info(
            f"Waiting for the manager to fetch Blender {', '.join(waiting)}. "
            "Will ask again on a later heartbeat."
        )
    else:
        logger.error(
            "Failed to install any required Blender versions. "
            "Will retry on next heartbeat cycle."
        )


def register_with_manager(hold=None):
    """
    Register with the manager via an authenticated heartbeat.

    Assumes enrollment already saved an API token (``agent.py`` waits in
    ``enrollment_start.wait_until_enrolled``); without one registration fails.
    ``hold`` is the current hold (WM-PA-2). After the first successful
    heartbeat, downloads ALL required Blender versions before polling (P2-F4).

    Returns:
        int or None: The worker ID, or None on failure.
    """
    global WORKER_ID, _versions_ready

    if not config.API_TOKEN:
        logger.critical(
            "No API token configured. The worker must be enrolled "
            "before register_with_manager()."
        )
        return None

    payload = get_system_info()
    payload['ui_url'] = _get_ui_url()
    payload['ui_cert_fingerprint'] = _get_ui_cert_fingerprint()
    payload['status'] = 'IDLE'
    payload['worker_boot_id'] = boot_id.BOOT_ID
    payload['hold'] = hold  # WM-PA-2: a worker that starts paused is held from its first report
    _add_unreal_payload(payload)
    card_payload.add_to(payload)  # FR-CR-1; display data only, never raises
    heartbeat_hooks.add_to(payload, registration=True)  # WM-ID-4 machine id, WM-NM-5 name request; never raises

    logger.info("Using existing API token for registration heartbeat.")
    response_data = api_handler.send_authenticated_heartbeat(payload)
    if not response_data:
        logger.error("Registration heartbeat failed.")
        return None

    WORKER_ID = response_data.get('id')
    if not WORKER_ID:
        logger.error("Heartbeat response did not include a worker ID.")
        return None

    logger.info(f"Heartbeat successful. Worker is registered as ID: {WORKER_ID}")
    heartbeat_hooks.handle_answer(response_data)  # the row's uuid and name, the name request's result; BM-3 rows
    _note_reported(payload, answered=True)

    card_choice.apply_manager_dismissals(response_data)  # FR-CR-6, from this authenticated answer only

    # Download all required versions before entering the poll loop (P2-F4).
    ready = _process_heartbeat_versions(response_data)
    if not ready:
        _log_versions_not_ready()
        # Return the worker ID but mark versions as not ready.
        # The main loop will skip polling until versions are available.
        _versions_ready = False

    return WORKER_ID


def send_heartbeat(is_busy=False, active_jobs=None, hold=None):
    """
    Sends a periodic heartbeat to the manager using auth headers.

    Includes the full system info (with available_tools) so the
    manager always has up-to-date version lists for claim validation.

    Processes the required_blender_versions from the response to
    keep installed versions in sync with manager requirements.

    Args:
        is_busy: True if the worker is currently rendering.
        active_jobs: Dict of active jobs for in-use version checks.
        hold: why no jobs are taken (paused, outside_hours, in_use) or None (WM-PA-2).
    """
    global _versions_ready
    if not WORKER_ID:
        logger.warning("Cannot send heartbeat, worker is not registered.")
        return

    payload = get_system_info()
    payload.pop('os', None)
    payload['ui_url'] = _get_ui_url()
    payload['ui_cert_fingerprint'] = _get_ui_cert_fingerprint()
    payload['status'] = 'RENDERING' if is_busy else 'IDLE'
    payload['worker_boot_id'] = boot_id.BOOT_ID  # live reconciliation needs it (#247)
    payload['hold'] = hold  # WM-PA-2: the pass's verdict, null when nothing holds the worker

    # Include schedule config in heartbeat (FR-10a).
    schedule_cfg = config.get_schedule_config()
    if schedule_cfg:
        payload['schedule'] = schedule_cfg
    _add_unreal_payload(payload)
    _add_active_job_ids(payload)
    card_payload.add_to(payload)
    heartbeat_hooks.add_to(payload)  # the pending name request (WM-NM-5), BM-19

    response_data = api_handler.send_authenticated_heartbeat(payload)
    _note_reported(payload, answered=bool(response_data))  # before version sync installs anything
    if response_data:
        heartbeat_hooks.handle_answer(response_data)
        card_choice.apply_manager_dismissals(response_data)
        ready = _process_heartbeat_versions(
            response_data, is_busy=is_busy,
            active_jobs=active_jobs or {}
        )
        _versions_ready = ready
        card_remote.handle_response(response_data)  # FR-CM-3: heartbeat answers only; never raises


def are_versions_ready():
    """Return True if at least one required Blender version is installed."""
    return _versions_ready
