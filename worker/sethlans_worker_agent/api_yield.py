# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the worker tells the manager when a render gives way to a person.

Split out of ``api_handler``, which re-exports both calls; its request helper
and headers are looked up there at each call.
"""
import logging
from typing import Any, Dict, Optional

import requests

from sethlans_worker_agent import claim_generation, config, keep_sending

logger = logging.getLogger(__name__)


def post_yield_event(
    worker_uuid: str,
    reason: str,
    grace_outcome: str,
    progress_at_yield: float,
    job_id: Optional[int] = None,
) -> bool:
    """Post a yield event to the manager (FR-9a).

    POST /api/heartbeat/{worker_uuid}/yield-event/ (WM-NM-1); the caller checked the uuid's shape.
    """
    url = f"{config.MANAGER_API_URL}heartbeat/{worker_uuid}/yield-event/"
    payload: Dict[str, Any] = {
        "reason": reason,
        "grace_outcome": grace_outcome,
        "progress_at_yield": progress_at_yield,
    }
    if job_id is not None:
        payload["job"] = job_id
    from sethlans_worker_agent import api_handler
    try:
        response = api_handler._retry_request(
            'post', url,
            json=payload, headers=api_handler.get_auth_headers(), timeout=10,
        )
        if api_handler.handle_auth_response(response):
            return False
        if response.status_code == 201:
            logger.info(
                "Yield event recorded: %s", reason,
            )
            return True
        logger.warning(
            "Yield event POST returned %d: %s",
            response.status_code, response.text,
        )
    except requests.exceptions.RequestException as e:
        logger.error("Failed to post yield event: %s", e)
    return False


def post_yield_requeue(job_id: int, reason: str):
    """Request yield-requeue for a job (FR-7a).

    POST /api/jobs/{id}/yield-requeue/

    Returns True when the job is back in the queue, ``keep_sending.TryAgain`` (false) while the manager is
    away, else False. A 409 is no fault: the job is no longer ours, or only the answer to an earlier call was lost.
    """
    url = f"{config.MANAGER_API_URL}jobs/{job_id}/yield-requeue/"
    from sethlans_worker_agent import api_handler
    try:
        response = api_handler._retry_request(
            'post', url,
            json={"reason": reason},
            headers={**api_handler.get_auth_headers(), **claim_generation.header(job_id)},
            timeout=(3, 5),  # three tries stay under the 30 s a stopping worker gets
        )
        if api_handler.handle_auth_response(response):
            return False
        if response.status_code == 200:
            logger.info("Job %s yield-requeued: %s", job_id, reason)
            return True
        elif response.status_code == 409:
            logger.info("Job %s is already gone from this worker: %s", job_id, response.text)
        else:
            logger.error(
                "Yield-requeue for job %s failed: %d %s",
                job_id, response.status_code, response.text,
            )
            return keep_sending.after_answer(response, final=False)
    except requests.exceptions.RequestException as e:
        logger.error("Failed to yield-requeue job %s: %s", job_id, e)
        return keep_sending.after_error(e, final=False)
    return False
