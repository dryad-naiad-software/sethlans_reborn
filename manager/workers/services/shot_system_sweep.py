# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A shot whose operating system has no machine left is opened to every system (#751).

The pieces of a split shot stay on one system
(``renderers/unreal_shot_system``).  When every machine of that system is
gone or unable, the waiting pieces would wait forever.  The heartbeat sweep
of an Unreal-enabled worker (``machine_sweep.ensure_for_worker``) then clears
``Job.unreal_split_shot`` of the waiting pieces and the version says once that
the shot comes from two systems.  Finished pieces and their frames are not
touched: nothing is rendered again.

A shot is opened when **all** hold (:func:`_other_system`):

* it has a DONE piece of system X and a QUEUED piece, none RENDERING; the
  version is not canceled, its upload is not on hold (#785) and the project is not paused;
* no eligible machine of X can still take one of its QUEUED pieces.  A machine
  **can** while it was ready within ``READY_WITHIN`` (``Worker.unreal_ready_at``,
  counted from the start of this manager at the earliest), is not ``paused`` or
  outside its hours, still offers the build, the manager's share, a card and the
  asset, has a pair that fits, is tested or waits for its test, and has no
  failure row for that piece.  Ready means that a heartbeat reported the share
  reachable and a measured card: both are missing for a moment after every
  restart, but a machine that has lost one of them for good is no machine;
* an available machine of another system has a pair that fits and may take one
  of the pieces.

**Reads, no locks:** one query when no such shot waits.  **Write, own
transaction per shot:** ``lock_project``, the Job rows of the shot by primary key,
ascending, ``lock_workers()``, the version's row, then every condition again.  A claim
holds its piece's Job row first: when it commits first the piece is RENDERING
here, when this commits first the claim reads a piece that is free.
"""

import logging
import threading
import time
from collections import defaultdict, namedtuple
from datetime import timedelta

from django.db import transaction
from django.db.models import BooleanField, Exists, ExpressionWrapper, OuterRef, Q, Subquery
from django.utils import timezone

from shared.unreal.shots_result import clean_text

from ..constants import UnrealKind
from ..constants_unreal import system_labels
from ..constants_worker import WorkerHold
from ..models import Job, JobFailure, JobStatus, Project, SequenceShot, SequenceSubmission, Worker
from ..models.job_failures import KEEPS_AWAY
from ..models.workers import reported_unreal_system, reports_share_reachable
from ..parent_status import lock_parent
from ..renderers.unreal_machine import (
    DOES_NOT_FIT, FAILED, FITS, could_serve_build, eligible_kinds, refuses_asset, serves_build, worker_kinds,
)
from ..worker_states import available_q, eligible_q
from .job_retry import key_states
from .machine_sweep import SWEEP_MAX_KEYS
from .memory_report_effects import add_to_version
from .row_locks import lock_own_rows
from .sethlans_share import configured_share
from .unreal_pilot import lock_project
from .worker_locks import lock_workers, workers_locked
from .worker_watch_state import watch_started_at

logger = logging.getLogger(__name__)

READY_WITHIN = timedelta(minutes=10)
# The sweep runs at most this often per process and set of builds, however many workers send heartbeats.
SWEEP_INTERVAL_S = 30
_last_run = {}
_last_run_lock = threading.Lock()
PAGE = 100
TWO_SYSTEMS = "Shot {name} was finished on two systems ({systems}); look at it closely."
_AWAY = (WorkerHold.PAUSED, WorkerHold.OUTSIDE_HOURS)
Shot = namedtuple('Shot', 'submission index project system')


class _Farm:
    """The eligible workers as one check reads them; the pair states and failure rows are the caller's."""

    def __init__(self, within=None):
        now = timezone.now()
        workers = Worker.objects.filter(eligible_q()).annotate(
            _available=ExpressionWrapper(available_q(now), output_field=BooleanField())).order_by('pk')
        if within is not None:
            workers = workers.filter(pk__in=sorted(within))
        self.workers = list(workers)
        self.share = configured_share()
        limit = now - READY_WITHIN
        just_started = (watch_started_at() or limit) > limit
        self.ready = {worker.pk for worker in self.workers
                      if just_started or (worker.unreal_ready_at and worker.unreal_ready_at >= limit)}

    def systems_available(self):
        """The systems with a machine that can render now."""
        return {reported_unreal_system(worker.unreal_capabilities) for worker in self.workers
                if worker._available and reports_share_reachable(worker.unreal_capabilities, self.share)} - {''}

    def may_go_on(self, worker, job, states):
        """Whether ``worker`` (of the shot's own system) can still take a piece like ``job``, now or soon."""
        if (worker.pk not in self.ready or worker.hold in _AWAY
                or not could_serve_build(worker, job.engine_build, self.share) or refuses_asset(worker, job.asset_id)):
            return False
        return any(states.get(_key(job) + (worker.pk, kind)) not in (DOES_NOT_FIT, FAILED)
                   for kind in worker_kinds(worker))

    def fits_now(self, worker, job, states):
        """Whether ``worker`` (of another system) could render a piece like ``job`` right now."""
        if (not worker._available or not serves_build(worker, job.engine_build, self.share)
                or refuses_asset(worker, job.asset_id)):
            return False
        return any(states.get(_key(job) + (worker.pk, kind)) == FITS for kind in eligible_kinds(worker))


def _key(job):
    return job.asset_id, job.asset.project.unreal_overrides_sha256, job.unreal_target_sha256


def _split_pieces():
    return Job.objects.filter(unreal_kind=UnrealKind.RENDER, unreal_split_shot__isnull=False)


def _waiting_shots(builds):
    """The split shots with a QUEUED piece, a DONE piece and none RENDERING, as a queryset of values rows."""
    of_shot = _split_pieces().filter(sequence_submission=OuterRef('sequence_submission_id'),
                                     unreal_split_shot=OuterRef('unreal_split_shot'))
    # All of them have the same system; ordered by it, the index ends each lookup at the first row.
    done = of_shot.filter(status=JobStatus.DONE).exclude(unreal_system='').order_by(
        'unreal_system').values('unreal_system')[:1]
    return _split_pieces().filter(
        status=JobStatus.QUEUED, engine_build__in=builds, asset__project__is_paused=False,
        sequence_submission__cancel_requested=False, asset__card_hold_since__isnull=True,
    ).annotate(_system=Subquery(done)).filter(
        ~Exists(of_shot.filter(status=JobStatus.RENDERING)), _system__isnull=False,
    ).order_by('sequence_submission_id', 'unreal_split_shot').values_list(
        'sequence_submission_id', 'unreal_split_shot', 'asset__project_id', '_system').distinct()


def _other_system(system, pieces, farm, states, kept_away):
    """The system the waiting ``pieces`` of one shot of ``system`` can go on with, or ``None`` to leave the shot.

    ``pieces`` are its QUEUED pieces (one key, one build); ``kept_away`` is ``{(job pk, worker pk)}``.
    """
    others = set()
    for worker in farm.workers:
        open_to = [job for job in pieces if (job.pk, worker.pk) not in kept_away]
        own = reported_unreal_system(worker.unreal_capabilities)
        if not own or not open_to:
            continue
        if own == system:
            if farm.may_go_on(worker, open_to[0], states):
                return None
        elif farm.fits_now(worker, open_to[0], states):
            others.add(own)
    return min(others) if others else None


def _facts(pieces, farm):
    """``(pair states, {(job pk, worker pk)} kept away)`` for the QUEUED ``pieces``: two queries."""
    away = JobFailure.objects.filter(KEEPS_AWAY, job__in=[job.pk for job in pieces], worker__isnull=False)
    states = key_states({_key(job) for job in pieces}, [worker.pk for worker in farm.workers])
    return states, set(away.values_list('job_id', 'worker_id'))


def _to_open(shots, farm):
    """The ``shots`` (one page) that the read without locks would open."""
    wanted = {(shot.submission, shot.index) for shot in shots}
    by_shot = defaultdict(list)
    for job in _split_pieces().filter(
            status=JobStatus.QUEUED, sequence_submission__in=sorted({submission for submission, _index in wanted}),
            unreal_split_shot__in=sorted({index for _submission, index in wanted}),
    ).select_related('asset__project').order_by('pk'):
        if (job.sequence_submission_id, job.unreal_split_shot) in wanted:
            by_shot[job.sequence_submission_id, job.unreal_split_shot].append(job)
    states, kept_away = _facts([job for jobs in by_shot.values() for job in jobs], farm)
    return [shot for shot in shots if by_shot[shot.submission, shot.index]
            and _other_system(shot.system, by_shot[shot.submission, shot.index], farm, states, kept_away)]


def _candidates(builds):
    """At most ``SWEEP_MAX_KEYS`` shots to open, read without locks; one query when no shot waits.

    The read is paged and the limit counts only shots that would be opened, so shots that wait for a machine of
    their own system never hide later ones.
    """
    rows, farm, found, after = _waiting_shots(builds), None, [], None
    while len(found) < SWEEP_MAX_KEYS:
        page = rows if after is None else rows.filter(
            Q(sequence_submission_id__gt=after[0])
            | Q(sequence_submission_id=after[0], unreal_split_shot__gt=after[1]))
        shots = [Shot(*row) for row in page[:PAGE]]
        if not shots:
            break
        if farm is None:
            farm = _Farm()
            systems = farm.systems_available()
            if not systems:
                break
            if len(systems) == 1:  # a shot of the only system that can render now has nowhere else to go
                rows = rows.exclude(_system=min(systems))
        after = shots[-1][:2]
        elsewhere = [shot for shot in shots if systems - {shot.system}]
        found += _to_open(elsewhere, farm) if elsewhere else []
        if len(shots) < PAGE:
            break
    return found[:SWEEP_MAX_KEYS]


def open_shot(project_id, submission_id, index):
    """Open one shot to every system if it still may be; the number of pieces opened.

    Raises:
        RuntimeError: called in a transaction that already locked the Worker rows (the
            Project and Job locks come first, so this starts its own transaction).
    """
    if workers_locked():
        raise RuntimeError("shot_system_sweep.open_shot must run in its own transaction, not after lock_workers")
    with transaction.atomic():
        try:
            project = lock_project(Project(pk=project_id))
        except Project.DoesNotExist:
            return 0
        # Read, then locked by primary key only: a claim or a result holds a piece's row and then changes the
        # index entry with its status, so a lock taken through that index could deadlock with it (InnoDB).
        ids = list(_split_pieces().filter(sequence_submission=submission_id, unreal_split_shot=index)
                   .order_by('pk').values_list('pk', flat=True))
        jobs = [job for job in lock_own_rows(Job.objects.filter(pk__in=ids), 'asset__project').order_by('pk')
                if job.unreal_split_shot == index]
        within = lock_workers()
        submission = lock_parent(SequenceSubmission, submission_id)
        if project.is_paused or submission is None or submission.cancel_requested:
            return 0
        waiting = [job for job in jobs if job.status == JobStatus.QUEUED]
        system = next((job.unreal_system for job in jobs if job.status == JobStatus.DONE and job.unreal_system), '')
        if (not system or not waiting or waiting[0].asset.card_hold_since is not None
                or any(job.status == JobStatus.RENDERING for job in jobs)):
            return 0
        farm = _Farm(within)
        other = _other_system(system, waiting, farm, *_facts(waiting, farm))
        if other is None:
            return 0
        Job.objects.filter(pk__in=[job.pk for job in waiting]).update(unreal_split_shot=None)
        name = SequenceShot.objects.filter(submission=submission_id, index=index).values_list('name', flat=True).first()
        add_to_version(submission_id, clean_text(TWO_SYSTEMS.format(
            name=name or index, systems=system_labels({system, other}))))
        logger.warning("Shot %s of sequence version %s has no %s machine left: %d waiting piece(s) are open to every "
                       "system.", name or index, submission_id, system, len(waiting))
        return len(waiting)


def _due(builds):
    """Whether the sweep of ``builds`` may run now; marks it as run."""
    now, key = time.monotonic(), tuple(sorted(builds))
    with _last_run_lock:
        for old in [each for each, at in _last_run.items() if now - at >= SWEEP_INTERVAL_S]:
            del _last_run[old]
        if key in _last_run:
            return False
        _last_run[key] = now
        return True


def open_stranded_shots(builds):
    """Open the split shots of ``builds`` whose system has no machine left; the number of pieces opened."""
    if not builds or not _due(builds):
        return 0
    try:
        shots = _candidates(builds)
    except Exception:  # a later heartbeat repeats the read
        logger.warning("The sweep of split shots failed to read; retried next heartbeat.", exc_info=True)
        return 0
    opened = 0
    for shot in shots:
        try:
            opened += open_shot(shot.project, shot.submission, shot.index)
        except Exception:  # one bad shot must not block the later ones
            logger.warning("Opening shot %s of sequence version %s failed; retried next heartbeat.", shot.index,
                           shot.submission, exc_info=True)
    return opened
