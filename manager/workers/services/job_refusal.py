# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker refuses an Unreal job: its machine cannot do this work at all (#751).

``failure_kind="refused"`` on a status ERROR report.  It is the machine's
fault and never the project's, so the other machines still get the job and
no try is counted.  ``job_retry.record_failure`` asks :func:`stored_kind`
first and hands a refusal to :func:`give_back`.

* **render:** the machine's ``fits`` results of the asset are tested again
  (``failure_records.stale_fits_records``) and the job goes back to the
  queue.  The row is only a mark: the machine's own memory test is refused
  next and keeps it away with the reason.  When the same machine refuses the
  same render a second time, that is a counted ``machine`` failure, so
  nothing can loop.
* **pilot:** stays a failed test, with the kind ``refused``.
* **shots, audio:** no memory test would find the cause (a missing sound
  plugin, say), so the row itself keeps the machine away
  (``models.job_failures.KEEPS_AWAY``).  When no machine is left,
  ``retry_sweep`` ends the job with :func:`nobody_message`.

Locks: the caller's Job row, then every Worker row, then the records by pk.
The texts name no machine: persons read them.
"""

import logging

from ..constants import Renderer, UnrealKind
from ..models import FailureKind, JobFailure
from ..models.job_failures import MAX_ERROR_LENGTH
from .failure_records import stale_fits_records
from .worker_locks import lock_workers

logger = logging.getLogger(__name__)

_REFUSED = "A computer of the farm refused this job"
_NOBODY = "No computer of the farm can do this"


def _with_reason(head, reason):
    reason = (reason or '').strip()[:MAX_ERROR_LENGTH]
    if not reason:
        return f"{head}."
    return f"{head}: {reason}" if reason.endswith(('.', '!', '?')) else f"{head}: {reason}."


def refused_message(reason):
    """What a refused job that waits for another machine says."""
    return _with_reason(_REFUSED, reason)


def nobody_message(reason):
    """The ERROR text of a refused sound or shots job that no machine can take any more."""
    return _with_reason(_NOBODY, reason)


def refusal_reason(rows):
    """The newest refusal's text among failure ``rows`` (any order), or ``None`` when none is a refusal."""
    refused = [row for row in rows if row.kind == FailureKind.REFUSED]
    return max(refused, key=lambda row: (row.failed_at, row.pk)).error if refused else None


def stored_kind(job, worker, reported):
    """The kind to handle the locked ``job``'s failure as, from the kind the worker ``reported``.

    A refusal counts for Unreal jobs only, and a project failure only for its renders and sound.  A refusal
    locks the Worker rows (a pilot's needs no lock: nothing but its row is written), and the second refusal of
    one render by the same machine is ``machine``.
    """
    if job.renderer != Renderer.UNREAL:
        return FailureKind.MACHINE
    if reported == FailureKind.REFUSED and job.unreal_kind != UnrealKind.PILOT:
        lock_workers()
        again = job.unreal_kind == UnrealKind.RENDER and JobFailure.objects.filter(
            job=job, worker=worker, kind=FailureKind.REFUSED).exists()
        return FailureKind.MACHINE if again else FailureKind.REFUSED
    if reported == FailureKind.REFUSED:
        return FailureKind.REFUSED
    judged = reported == FailureKind.PROJECT and job.unreal_kind in (UnrealKind.RENDER, UnrealKind.AUDIO)
    return FailureKind.PROJECT if judged else FailureKind.MACHINE


def give_back(job, worker, changes):
    """Put the locked, refused ``job`` back in the queue without counting a try; saves it.

    ``changes`` are the worker's report; only its log and its render time are kept.
    """
    from ..views.stuck_jobs import requeue_uncounted  # views import the services
    error = (changes.get('error_message') or '')[:MAX_ERROR_LENGTH]
    if job.unreal_kind == UnrealKind.RENDER:
        stale_fits_records(job, worker)
    JobFailure.objects.create(job=job, worker=worker, worker_name=worker.name, kind=FailureKind.REFUSED, error=error)
    kept = [field for field in ('last_output', 'render_time_seconds') if field in changes]
    for field in kept:
        setattr(job, field, changes[field])
    requeue_uncounted(job, refused_message(error), extra_fields=kept)
    logger.info("Job %s (%s) was refused by worker %s; it waits for another machine.", job.pk, job.unreal_kind,
                worker.name)
