# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which status a job may be given by a change through the API.

RENDERING is in no list: only a claim starts a job, because only the claim names its machine (#900).
"""

from .models import JobStatus

# QUEUED->(claim) RENDERING->DONE/ERROR/CANCELED
VALID_STATUS_TRANSITIONS = {
    JobStatus.QUEUED: [JobStatus.CANCELED],
    JobStatus.RENDERING: [JobStatus.DONE, JobStatus.ERROR, JobStatus.CANCELED],
    JobStatus.ERROR: [JobStatus.QUEUED],
    JobStatus.DONE: [],
    JobStatus.CANCELED: [JobStatus.QUEUED],
}


def may_become(status, new_status):
    """Whether a job in ``status`` may be set to ``new_status``."""
    return new_status in VALID_STATUS_TRANSITIONS.get(status, [])


def canceled_fields(now):
    """What a bulk cancel writes on the waiting and running jobs it ends; ``now`` is the manager's time."""
    return {'status': JobStatus.CANCELED, 'completed_at': now, 'assigned_worker': None, 'is_paused': False,
            'unreal_memory_report': None}
