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
  nothing can loop.  When no machine is left, ``retry_sweep`` ends it (#793).
* **pilot:** stays a failed test, with the kind ``refused``.
* **shots, audio:** no memory test would find the cause (a missing sound
  plugin, say), so the row itself keeps the machine away
  (``models.job_failures.KEEPS_AWAY``).  When no machine is left,
  ``retry_sweep`` ends the job with :func:`nobody_message`.

A render that **filled the graphics card** (``failure_kind="card_full"``,
#788; so far only a Linux worker can tell) goes back the same way when its
machine's memory result is open again (:func:`_tests_again`): the memory
report, which comes before the error, turned the result and asked for the
second test, so the same machine may take the job once it fits.  No result is
staled here: a newer one may already fit.  Otherwise, and the second time on the
same machine, it is a counted ``machine`` failure.  A marked job that no
machine can take any more is ended by ``retry_sweep`` with
:func:`given_back_message`.

Locks: the caller's Job row, then every Worker row, then the records by pk.
The texts name no machine: persons read them.
"""

import logging

from ..constants import Renderer, UnrealKind
from ..models import FailureKind, JobFailure
from ..models.job_failures import MAX_ERROR_LENGTH
from ..renderers.unreal_machine import FITS, NOT_TRIED, RETEST_DUE, TESTING, current_records, pair_state_case
from .failure_records import key_target, reported_record_pk, stale_fits_records
from .worker_locks import lock_workers

logger = logging.getLogger(__name__)

_REFUSED = "A computer of the farm refused this job"
_NOBODY = "No computer of the farm can do this"
_FULL_NOBODY = "The graphics card's memory was full, and no computer of the farm can render this now"
CARD_FULL_NOTE = "The graphics card's memory was full."
_FULL_WAITS = f"{CARD_FULL_NOTE} The job waits for a new memory test on that computer or for another computer."


def _with_reason(head, reason):
    reason = (reason or '').strip()[:MAX_ERROR_LENGTH]
    if not reason:
        return f"{head}."
    return f"{head}: {reason}" if reason.endswith(('.', '!', '?')) else f"{head}: {reason}."


def refused_message(reason):
    """What a refused job that waits for another machine says."""
    return _with_reason(_REFUSED, reason)


def nobody_message(reason):
    """The ERROR text of a refused job that no machine can take any more."""
    return _with_reason(_NOBODY, reason)


def _newest(rows):
    return max(rows, key=lambda row: (row.failed_at, row.pk))


def refusal_reason(rows):
    """The newest refusal's text among failure ``rows`` (any order), or ``None`` when none is a refusal."""
    refused = [row for row in rows if row.kind == FailureKind.REFUSED]
    return _newest(refused).error if refused else None


def given_back_message(rows):
    """The ERROR text of a job without a counted try that no machine can take any more, from its newest failure row."""
    last = _newest(rows)
    return _with_reason(_FULL_NOBODY, last.error) if last.kind == FailureKind.CARD_FULL else nobody_message(last.error)


def _tests_again(job, worker):
    """Whether the memory result the locked ``job`` ran on is open again; call after ``lock_workers()``.

    Its accepted memory report names the result and the card kind (never its old answer: another job may have
    changed the result since).  Open is a pair that is not tried for the job's present key, waits for a test, is
    tested right now, or fits by a newer result.  Without a report nothing is known, so nothing is open.
    """
    used = reported_record_pk(job)
    if used is None:
        return False
    kind = job.unreal_memory_report['report'].get('card_kind')
    row = current_records(job.asset_id, job.asset.project.unreal_overrides_sha256, key_target(job)).filter(
        worker=worker, card_kind=kind).annotate(_state=pair_state_case()).order_by('-pk').values_list(
        'pk', '_state').first()
    pk, state = row or (None, NOT_TRIED)
    return state in (NOT_TRIED, RETEST_DUE, TESTING) or (state == FITS and pk != used)


def _marked(job, worker, kind):
    return JobFailure.objects.filter(job=job, worker=worker, kind=kind).exists()


def stored_kind(job, worker, reported):
    """The kind to handle the locked ``job``'s failure as, from the kind the worker ``reported``.

    A refusal counts for Unreal jobs only, a project failure only for its renders and sound, a full card only
    for its renders, a card fault for all but ``shots``, which opens no card (#785).  A refusal and a full card
    lock the Worker rows (a pilot's refusal needs no lock: nothing but its row is written), and the second one of
    one render by the same machine is ``machine``.
    """
    if job.renderer != Renderer.UNREAL:
        return FailureKind.MACHINE
    if reported == FailureKind.REFUSED and job.unreal_kind != UnrealKind.PILOT:
        lock_workers()
        again = job.unreal_kind == UnrealKind.RENDER and _marked(job, worker, reported)
        return FailureKind.MACHINE if again else FailureKind.REFUSED
    if reported == FailureKind.REFUSED:
        return FailureKind.REFUSED
    if reported == FailureKind.CARD_FULL and job.unreal_kind == UnrealKind.RENDER:
        lock_workers()
        waits = _tests_again(job, worker) and not _marked(job, worker, reported)
        return FailureKind.CARD_FULL if waits else FailureKind.MACHINE
    judged = {FailureKind.PROJECT: (UnrealKind.RENDER, UnrealKind.AUDIO),
              FailureKind.CARD_FAULT: (UnrealKind.RENDER, UnrealKind.AUDIO, UnrealKind.PILOT)}
    return reported if job.unreal_kind in judged.get(reported, ()) else FailureKind.MACHINE


def give_back(job, worker, changes, kind=FailureKind.REFUSED):
    """Put the locked ``job`` back in the queue without counting a try; saves it.

    ``kind`` is ``refused`` or ``card_full``.  ``changes`` are the worker's report; only its log and its render time
    are kept.
    """
    from ..views.stuck_jobs import requeue_uncounted  # views import the services
    refused = kind == FailureKind.REFUSED
    error = (changes.get('error_message') or '')[:MAX_ERROR_LENGTH]
    if refused and job.unreal_kind == UnrealKind.RENDER:
        stale_fits_records(job, worker)
    JobFailure.objects.create(job=job, worker=worker, worker_name=worker.name, kind=kind, error=error)
    kept = [field for field in ('last_output', 'render_time_seconds') if field in changes]
    for field in kept:
        setattr(job, field, changes[field])
    requeue_uncounted(job, refused_message(error) if refused else _FULL_WAITS, extra_fields=kept)
    logger.info("Job %s (%s) was given back by worker %s (%s); it is not a counted try.", job.pk, job.unreal_kind,
                worker.name, kind)
