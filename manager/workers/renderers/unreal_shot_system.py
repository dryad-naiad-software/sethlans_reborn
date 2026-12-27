# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One shot, one operating system (#751).

Unreal draws the same frame slightly differently on Windows and Linux, so a
shot cut into several pieces is rendered on one system.  The planner marks
its pieces with ``Job.unreal_split_shot``; the claim writes
``Job.unreal_system``.  A shot's system is the system of its pieces that are
RENDERING or DONE; it is never stored on the shot, so nothing has to be
cleared when a piece goes back to the queue.

* The poll leaves out a piece whose shot belongs to another system
  (:func:`not_bound_elsewhere_q`).
* The claim asks again (:func:`split_shot_rejection`) under the version's
  lock.  Lock order: Job, the caller's Worker row, SequenceSubmission, as
  every other path; two claims of one shot meet at that lock, and the second
  reads what the first committed.

``services/shot_system_sweep`` opens a shot to every system when no machine
of its own system can go on.
"""

from django.db.models import Exists, OuterRef, Q

from ..constants import UnrealKind
from ..constants_unreal import UNREAL_SYSTEMS
from ..models import Job, JobStatus, SequenceSubmission
from ..models.workers import reported_unreal_system
from ..parent_status import lock_parent

OTHER_SYSTEM_MESSAGE = "Another piece of this shot was rendered on another operating system; this one has to match it."
# The pieces that give a shot its system.
BINDING = (JobStatus.RENDERING, JobStatus.DONE)


def _bound_elsewhere(submission, shot, system):
    """The pieces of a split shot that belong to a system other than ``system`` (values or ``OuterRef``)."""
    return Job.objects.filter(
        sequence_submission=submission, unreal_split_shot=shot, unreal_kind=UnrealKind.RENDER, status__in=BINDING,
        unreal_system__in=[other for other in UNREAL_SYSTEMS if other != system],
    )


def not_bound_elsewhere_q(worker):
    """The poll's condition on a render job: no split shot, or a shot that belongs to ``worker``'s system or to none."""
    system = reported_unreal_system(worker.unreal_capabilities)
    return Q(unreal_split_shot__isnull=True) | ~Exists(
        _bound_elsewhere(OuterRef('sequence_submission_id'), OuterRef('unreal_split_shot'), system))


def split_shot_rejection(worker, job):
    """Why ``worker`` may not claim the locked ``job`` for its shot's system, or ``None``.

    Takes the version's lock for a piece of a split shot only; call it last, with the Job and the Worker row
    locked, in the transaction that saves the claim.
    """
    if job.unreal_split_shot is None or job.sequence_submission_id is None:
        return None
    lock_parent(SequenceSubmission, job.sequence_submission_id)
    system = reported_unreal_system(worker.unreal_capabilities)
    bound = _bound_elsewhere(job.sequence_submission_id, job.unreal_split_shot, system).exists()
    return OTHER_SYSTEM_MESSAGE if bound else None
