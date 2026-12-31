# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
When a render may be paused, resumed, requeued, canceled or re-prioritised.

The action routes decide with these rules under their locks, and the list of a project's renders (#867)
uses the same ones to say what is possible, so the two cannot drift apart.
"""

from functools import reduce
from operator import or_

from django.db.models import Q

from ..constants import JobPriority
from ..constants_sequence import FINAL_SEQUENCE_STATUSES, SequenceStatus
from ..models import JobStatus
from ..parent_status_rules import ASSEMBLY_FAILURE_PREFIXES

# Which jobs of an animation or tiled job its ``pause/``, ``unpause/`` and ``requeue/`` change.
PAUSABLE = Q(status=JobStatus.QUEUED, is_paused=False)
RESUMABLE = Q(status=JobStatus.QUEUED, is_paused=True)
REQUEUEABLE = Q(status__in=(JobStatus.ERROR, JobStatus.CANCELED))
# Of rows in ERROR: their tiles could not be joined (``parent_status_rules.is_assembly_failure`` for the database).
JOIN_FAILED = reduce(or_, (Q(error_message__startswith=prefix) for prefix in ASSEMBLY_FAILURE_PREFIXES))


def job_pause_refusal(status, is_paused):
    """Why a job cannot be paused, or ``None``."""
    if status != JobStatus.QUEUED:
        return "Only QUEUED jobs can be paused."
    return "Job is already paused." if is_paused else None


def priority_is_admins(priority):
    """Whether work at ``priority`` may only be changed by an admin (UR-DO-3)."""
    return priority > JobPriority.NORMAL


def lacks_places(status, rows, places):
    """An unfinished tiled job with fewer tile ``rows`` than ``places`` in its grid can never be assembled."""
    return status != JobStatus.DONE and rows < places


def version_canceled(status, cancel_requested):
    """Whether an Unreal version was canceled: nothing of it is rendered or built again."""
    return bool(cancel_requested) or status == SequenceStatus.CANCELED


def nothing_to_cancel(status, active_jobs):
    """Whether an Unreal version has finished and none of its pieces or sound jobs waits or runs."""
    return status in FINAL_SEQUENCE_STATUSES and not active_jobs
