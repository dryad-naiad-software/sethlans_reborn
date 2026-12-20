# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Authentication state management for authenticated manager API calls.

Handles:
- Auth header construction for manager API requests.
- Auth failure detection (401/403) and the polling-stop flag.
- Authenticated heartbeat API call.
- Retention of rendered output when uploads fail due to auth errors.

Enrollment-specific helpers have moved to
``sethlans_worker_agent.enrollment_client`` and are no longer part of
this module.
"""
import logging
import os
import shutil
import threading
from pathlib import Path
from typing import Optional, Dict, Any

import requests

from sethlans_worker_agent import config, manager_state
from sethlans_worker_agent.identity import token_drop

logger = logging.getLogger(__name__)

# Set when the manager refuses this worker's token (401, or 403 "Invalid token."). ``_refused_token`` is the
# token that request carried: the flag counts only while ``config.API_TOKEN`` still is that token (or is
# empty), so a newer token that is live (a heartbeat 401 kept it, or an in-flight request with the old one
# answered late) is never stopped by it (WM-PA-5). ``None`` means any token (a flag set without one).
_auth_failed = threading.Event()
_refused_token: Optional[str] = None


def is_auth_failed():
    """Return True if the token in use was refused: polling stops and renders stop like a take-back."""
    if not _auth_failed.is_set():
        return False
    return _refused_token is None or not config.API_TOKEN or config.API_TOKEN == _refused_token


def clear_auth_failed():
    """Forget an authentication failure: a new token was loaded at start-up (WM-PA-5).

    Never called on a heartbeat answer alone (a 200 does not prove the refused token was replaced).
    """
    global _refused_token
    if _auth_failed.is_set():
        _auth_failed.clear()
        _refused_token = None
        logger.info("Worker: a new token is in use; job polling and rendering may resume.")


def _mark_refused(response) -> None:
    """Set the flag, remembering the token the refused request carried (else the one in use now)."""
    global _refused_token
    sent = None
    try:
        header = response.request.headers.get('Authorization')
    except AttributeError:
        header = None
    if isinstance(header, str) and header.startswith('Token '):
        sent = header[len('Token '):]
    _refused_token = sent if sent is not None else config.API_TOKEN
    _auth_failed.set()


def get_auth_headers():
    """
    Return authentication headers for manager API requests.

    Returns a dict with the Authorization header when an API token
    is configured, or an empty dict otherwise.
    """
    if config.API_TOKEN:
        return {"Authorization": f"Token {config.API_TOKEN}"}
    return {}


def _is_invalid_token(response) -> bool:
    """Whether a 403 answer says the token itself is refused (``detail`` exactly "Invalid token.", WM-PA-5)."""
    try:
        detail = response.json().get('detail')
    except (ValueError, AttributeError):
        return False
    return detail == 'Invalid token.'


def handle_auth_response(response):
    """
    Check for authentication/authorization failures.

    Returns True if the response indicates an auth error that
    should abort the current operation. A 401, or a 403 whose detail
    says "invalid token", also sets the auth-failed flag: polling stops
    and running renders are stopped like a take-back (WM-PA-5). Any
    other 403 (a refused operation) does not.
    """
    if response.status_code == 401:
        logger.error(
            "Authentication failed. Token may be revoked. "
            "Stopping job polling."
        )
        _mark_refused(response)
        return True
    if response.status_code == 403:
        if _is_invalid_token(response):
            logger.error("The manager refused this worker's token (403 invalid token). Stopping job polling.")
            _mark_refused(response)
        else:
            logger.warning("Permission denied for this operation.")
        return True
    return False


def retain_failed_upload(job_id: int, output_file_path: str):
    """
    Copy a rendered output file to the failed_uploads/ directory
    when upload fails due to auth error, so output is not lost.
    """
    try:
        failed_dir = Path(config.FAILED_UPLOADS_DIR)
        failed_dir.mkdir(parents=True, exist_ok=True)
        dest = failed_dir / f"{job_id}_{os.path.basename(output_file_path)}"
        shutil.copy2(output_file_path, dest)
        logger.error(
            f"Upload failed (auth error). Output retained at: {dest}"
        )
    except OSError as e:
        logger.error(
            f"Failed to retain output for job {job_id}: {e}"
        )


def _log_heartbeat_forbidden(response) -> None:
    """Log the manager's reason for rejecting a heartbeat with 403.

    The manager returns 403 when this worker's token does not belong to
    a worker, or when the reported hostname no longer matches the
    enrolled worker (e.g. the machine was renamed; issue #215).  The
    ``detail`` text tells the operator to re-enroll, so surface it
    instead of the generic "Permission denied" line.  The detail is
    logged with ``%r`` so control characters from the server cannot
    forge extra log lines.
    """
    try:
        detail = response.json().get('detail', '')
    except (ValueError, AttributeError):
        detail = ''
    if detail:
        logger.error(
            "Manager rejected heartbeat (403): %r", str(detail)[:500],
        )
    else:
        logger.error("Manager rejected heartbeat (403): no reason given")


def send_authenticated_heartbeat(
    retry_func, payload: Dict[str, Any]
) -> Optional[Dict]:
    """
    Send a heartbeat with the API token for an already-enrolled worker.

    Args:
        retry_func: The _retry_request function from api_handler.
        payload: System info dict for the heartbeat.

    Returns:
        The response JSON dict on success, or None on failure.
    """
    heartbeat_url = f"{config.MANAGER_API_URL}heartbeat/"
    sent_token = config.API_TOKEN
    try:
        response = retry_func(
            'post', heartbeat_url,
            json=payload, headers=get_auth_headers(), timeout=5
        )
        if response.status_code == 401:
            token_drop.drop_failed_token(sent_token)  # WM-PA-5: only a heartbeat 401 drops the token
            if not config.API_TOKEN:
                manager_state.set_state(manager_state.NOT_ENROLLED)  # the saved token is gone (WM-PA-4)
        if response.status_code == 403:
            # Logged here with the manager's reason; skip the generic
            # handle_auth_response() warning so a 403 logs once.
            _log_heartbeat_forbidden(response)
            return None
        if handle_auth_response(response):
            return None
        response.raise_for_status()
        return response.json()
    except requests.exceptions.RequestException as e:
        logger.warning(f"Could not send periodic heartbeat: {e}")
    return None
