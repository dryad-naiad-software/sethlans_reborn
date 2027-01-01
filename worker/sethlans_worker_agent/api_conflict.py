# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Handling of the manager's 409 "job no longer yours" response (issue #217).

The manager rejects a status report or an output upload with HTTP 409
when the job was canceled, requeued or reassigned while this worker was
rendering it.  That is an expected outcome of an admin action, not a
worker failure, so it is logged at INFO and the job is dropped locally.

A job that was deleted meanwhile (404) is no longer ours either (#897).
"""

import logging

logger = logging.getLogger(__name__)

HTTP_CONFLICT = 409
HTTP_NOT_FOUND = 404
# How the manager's 404 for a deleted job begins; another 404 (setup mode answers one everywhere) says nothing of the job.
JOB_DELETED = "No Job matches"

# What ``api_handler.update_job_status`` returns for that 409.
NO_LONGER_ASSIGNED = 'no_longer_assigned'


class JobNoLongerAssigned(Exception):
    """The manager no longer accepts results for this job from us."""

    def __init__(self, job_id, reason=''):
        super().__init__(f"Job {job_id} is no longer assigned to this worker. {reason}".strip())
        self.job_id = job_id
        self.reason = reason


def conflict_reason(response):
    """The manager's reason from a 4xx JSON body (``error`` or ``detail``), or '' (#400 uses it for claims)."""
    try:
        body = response.json()
    except ValueError:
        return ''
    if isinstance(body, dict):
        return str(body.get('error') or body.get('detail') or '')
    return ''


def is_job_conflict(response, job_id, action):
    """Return True (and log at INFO) if ``response`` says the job is no longer ours: 409, or 404 for a deleted job.

    Args:
        response: The ``requests`` response.
        job_id: The job the request was for.
        action: What was sent, for the log line (e.g. ``"status update"``).
    """
    if response is None:
        return False
    deleted = response.status_code == HTTP_NOT_FOUND and conflict_reason(response).startswith(JOB_DELETED)
    if response.status_code != HTTP_CONFLICT and not deleted:
        return False
    logger.info(
        "Manager rejected the %s for job %s: the job was canceled, "
        "requeued, reassigned or deleted meanwhile. %s",
        action, job_id, conflict_reason(response),
    )
    return True
