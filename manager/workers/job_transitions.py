# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which status a job may take next."""

from .models import JobStatus

# QUEUED->RENDERING->DONE/ERROR/CANCELED
VALID_STATUS_TRANSITIONS = {
    JobStatus.QUEUED: [JobStatus.RENDERING, JobStatus.CANCELED],
    JobStatus.RENDERING: [JobStatus.DONE, JobStatus.ERROR, JobStatus.CANCELED],
    JobStatus.ERROR: [JobStatus.QUEUED],
    JobStatus.DONE: [],
    JobStatus.CANCELED: [JobStatus.QUEUED],
}


def may_become(status, new_status):
    """Whether a job in ``status`` may be set to ``new_status``."""
    return new_status in VALID_STATUS_TRANSITIONS.get(status, [])
