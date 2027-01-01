# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Handles all direct API communication between the worker agent and the manager.

This module abstracts the underlying `requests` calls into a set of functions
that are specific to the Sethlans Reborn API contract. It is responsible for
polling, claiming, and updating the status of jobs, as well as uploading
render outputs. All manager-bound requests include authentication headers.

All outbound HTTP calls use thread-local ``requests.Session`` instances
with TLS certificate fingerprint pinning (see ``tls_adapter``).

Auth state management is delegated to the api_auth module.
"""
import logging
import time
import uuid
from typing import Optional, Dict, Any, List

import requests

from sethlans_worker_agent import claim_generation, config, keep_sending
from sethlans_worker_agent.tls_adapter import get_session
from sethlans_worker_agent.api_conflict import NO_LONGER_ASSIGNED, conflict_reason, is_job_conflict
from sethlans_worker_agent.api_auth import (
    get_auth_headers,
    handle_auth_response,
    is_auth_failed,
    send_authenticated_heartbeat as _send_authenticated_heartbeat,
)

logger = logging.getLogger(__name__)

MAX_RETRIES = 3
BACKOFF_BASE = 1  # seconds

# Re-export for backward compatibility and use by agent.py
is_auth_failed = is_auth_failed  # noqa: F811


def _is_retryable(exception=None, response=None):
    """Check if a request failure is transient and worth retrying."""
    if exception is not None:
        return isinstance(exception, (
            requests.exceptions.ConnectionError,
            requests.exceptions.Timeout,
        ))
    if response is not None:
        # Never retry auth errors -- they are not transient.
        if response.status_code in (401, 403):
            return False
        return response.status_code >= 500
    return False


def _retry_request(method, url, **kwargs):
    """
    Execute a session request with retry and exponential backoff.

    Args:
        method: HTTP method string ('get', 'post', 'patch', etc.).
        url: The target URL.
        **kwargs: Passed through to ``session.request()``.

    Retries on connection errors, timeouts, and 5xx responses.
    Does NOT retry on 4xx (client errors) or successful responses.

    Returns:
        The requests.Response object on success or last attempt.

    Raises:
        requests.exceptions.RequestException: If all retries are
        exhausted and the last attempt raised an exception.
    """
    last_exception = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            session = get_session()
            response = session.request(method, url, **kwargs)
            if _is_retryable(response=response) and attempt < MAX_RETRIES:
                wait = BACKOFF_BASE * (2 ** (attempt - 1))
                logger.warning(
                    f"Retry {attempt}/{MAX_RETRIES}: server returned "
                    f"{response.status_code}, waiting {wait}s..."
                )
                time.sleep(wait)
                continue
            return response
        except (requests.exceptions.ConnectionError,
                requests.exceptions.Timeout) as e:
            last_exception = e
            if attempt < MAX_RETRIES:
                wait = BACKOFF_BASE * (2 ** (attempt - 1))
                logger.warning(
                    f"Retry {attempt}/{MAX_RETRIES}: "
                    f"{type(e).__name__}, waiting {wait}s..."
                )
                time.sleep(wait)
            else:
                raise
        except requests.exceptions.RequestException:
            raise
    raise last_exception


def poll_for_available_jobs(
    params: Dict[str, str]
) -> Optional[List[Dict[str, Any]]]:
    """
    Polls the manager's API for available jobs matching the given params.

    The caller is responsible for including the ``device_prefs`` CSV
    parameter (e.g. ``"GPU,ANY"``) in ``params`` when filtering by
    currently free worker slots (FR-9a). The manager validates
    ``device_prefs`` server-side; invalid or empty values return HTTP 400.

    Returns:
        A list of job data dictionaries if available, otherwise None.
    """
    poll_url = f"{config.MANAGER_API_URL}jobs/"
    logger.debug(f"Polling for jobs with params: {params}")
    try:
        response = _retry_request(
            'get', poll_url,
            params=params, headers=get_auth_headers(), timeout=10
        )
        if handle_auth_response(response):
            return None
        response.raise_for_status()
        available_jobs = response.json()
        if available_jobs:
            return available_jobs
    except requests.exceptions.RequestException as e:
        logger.error(f"Could not poll for jobs: {e}")
    return None


def claim_job(job_id: int, worker_id: int, device: Dict[str, Any]) -> bool:
    """
    Attempts to atomically claim a specific job for this worker; ``device`` is what it reserved for it (#881).

    Every attempt carries the same ``claim_key``, so the manager confirms a claim it has already granted
    when its answer was late or lost (#898).

    Returns:
        True if the job was successfully claimed (HTTP 200).
    """
    claim_url = f"{config.MANAGER_API_URL}jobs/{job_id}/claim/"
    try:
        resp = _retry_request(
            'post', claim_url,
            json={"worker_id": worker_id, "device": device, "claim_key": uuid.uuid4().hex},
            headers=get_auth_headers(), timeout=5
        )
        if handle_auth_response(resp):
            return False
        if resp.status_code == 200:
            claim_generation.record(job_id, resp)
            return True
        elif resp.status_code == 409:  # the manager's own reason, not a guess (#400)
            logger.warning("Manager refused the claim of job %s: %s", job_id,
                           conflict_reason(resp) or resp.text[:200])
        else:
            logger.error(
                f"Failed to claim job {job_id}. "
                f"Status: {resp.status_code}, "
                f"Response: {resp.text}"
            )
    except requests.exceptions.RequestException as e:
        logger.error(
            f"API error while trying to claim job {job_id}: {e}"
        )
    return False


def update_job_status(job_id: int, payload: Dict[str, Any]):
    """PATCH a job's status: True if applied, NO_LONGER_ASSIGNED on 409 (#217), ``TryAgain`` while away (#897), else False."""
    update_url = f"{config.MANAGER_API_URL}jobs/{job_id}/"
    try:
        response = _retry_request('patch', update_url, json=payload,
                                  headers={**get_auth_headers(), **claim_generation.header(job_id)}, timeout=5)
        if handle_auth_response(response):
            return False
        if is_job_conflict(response, job_id, "status update"):  # requeued/reassigned/canceled: INFO only
            return NO_LONGER_ASSIGNED
        if (again := keep_sending.after_answer(response)) is not None:
            logger.error("Failed to update job status for job %s: %s", job_id, again.reason)
            return again
        response.raise_for_status()
        logger.debug("Sent status update for job %s. Payload: %s", job_id, payload)
        return True
    except requests.exceptions.RequestException as e:
        logger.error(f"Failed to update job status for job {job_id}: {e}")
        return keep_sending.after_error(e, final=False)


# upload_render_output lives in api_upload.py (extracted for file size
# compliance). Re-exported here so existing callers keep working.
from sethlans_worker_agent.api_upload import upload_render_output  # noqa: E402, F401


def get_job_status(job_id: int) -> Optional[str]:
    """
    Fetch the current status of a job from the manager.

    Performs GET /api/jobs/{job_id}/ with auth headers.

    Returns:
        The job status string (e.g., 'CANCELED'), or None on error.
    """
    job_url = f"{config.MANAGER_API_URL}jobs/{job_id}/"
    try:
        response = _retry_request(
            'get', job_url,
            headers=get_auth_headers(), timeout=5
        )
        if handle_auth_response(response):
            return None
        if response.status_code == 200:
            return response.json().get('status')
    except requests.exceptions.RequestException:
        pass
    return None


def send_authenticated_heartbeat(
    payload: Dict[str, Any]
) -> Optional[Dict]:
    """Send a heartbeat with the API token."""
    return _send_authenticated_heartbeat(_retry_request, payload)


# The yield calls live in api_yield.py (file size); re-exported here for the existing callers.
from sethlans_worker_agent.api_yield import post_yield_event, post_yield_requeue  # noqa: E402, F401
