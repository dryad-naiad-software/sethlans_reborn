# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: when the sweep of split shots runs, what it reads and what an error does (#751, UL-MGR-3).
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Job, JobFailure, SequenceSubmission
from workers.services import shot_system_sweep

from .system_helpers import (
    KEPT, OPEN, TWO_SYSTEMS, WINDOWS, beat, done, is_split, on_system, set_state, split_pieces, unseen,
    warnings_of,
)

pytestmark = pytest.mark.django_db


def test_a_version_canceled_between_the_read_and_the_locks_is_left_alone(split_farm, monkeypatch,
                                                                         django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: every condition is asked again under the locks."""
    submission, (win, win_client), (lin, _client) = split_farm
    unseen(lin, 11)
    real = shot_system_sweep.open_shot
    opened = []

    def cancel_first(*args):
        SequenceSubmission.objects.filter(pk=submission.pk).update(cancel_requested=True)
        opened.append(real(*args))
        return opened[-1]

    monkeypatch.setattr(shot_system_sweep, 'open_shot', cancel_first)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert opened == [0] and is_split(submission) == KEPT and TWO_SYSTEMS not in warnings_of(submission)


def _copy_shot(submission, shot):
    """Another split shot with a DONE and a QUEUED piece, outside the first one's frames."""
    for piece, status in zip(split_pieces(submission)[:2], ('DONE', 'QUEUED')):
        piece.pk, piece.name, piece.status, piece.unreal_split_shot = None, f'copy {shot} {status}', status, shot
        piece.start_frame = piece.end_frame = 100 * shot
        piece.save(force_insert=True)


def _sweep_reads(builds):
    with CaptureQueriesContext(connection) as ctx:
        shot_system_sweep.open_stranded_shots(builds)
    return len(ctx.captured_queries)


def test_what_the_sweep_costs(split_farm):
    """#751: one read when no such shot waits; two more (the workers, the share) when the farm has one system."""
    submission, (win, _client), (lin, _lin_client) = split_farm
    builds = [split_pieces(submission)[0].engine_build]
    on_system(lin, WINDOWS)
    done(split_pieces(submission)[0], WINDOWS)
    assert _sweep_reads(builds) == 3
    Job.objects.filter(sequence_submission=submission, status='QUEUED').update(status='CANCELED')
    assert _sweep_reads(builds) == 1


def test_many_stranded_shots_cost_no_query_each(split_farm):
    """#751: pieces, failure rows and results are read once for a page of shots."""
    submission, _win, (lin, _client) = split_farm
    builds = [split_pieces(submission)[0].engine_build]
    set_state(submission, _win[0], verdict='does_not_fit')   # nothing to open: the reads alone
    unseen(lin, 11)
    before = _sweep_reads(builds)
    for shot in range(10, 15):
        _copy_shot(submission, shot)
    assert _sweep_reads(builds) == before


def test_a_shot_that_must_wait_does_not_hide_the_next_one(split_farm, monkeypatch):
    """#751, UL-MGR-3: the read goes on page by page past a shot nobody can take over."""
    submission, (win, _client), (lin, _lin_client) = split_farm
    monkeypatch.setattr(shot_system_sweep, 'PAGE', 1)
    unseen(lin, 11)
    _copy_shot(submission, 10)
    for piece in split_pieces(submission)[1:]:
        JobFailure.objects.create(job=piece, worker=win, worker_name=win.name)
    assert shot_system_sweep.open_stranded_shots([split_pieces(submission)[0].engine_build]) == 1
    assert is_split(submission) == KEPT
    assert not Job.objects.filter(status='QUEUED', unreal_split_shot=10).exists()


def test_not_inside_a_transaction_that_holds_the_worker_rows(split_farm):
    """#751: Project and Job locks come before the Worker rows, so the opening starts its own transaction."""
    from django.db import transaction

    from workers.services.worker_locks import lock_workers
    submission, _win, _lin = split_farm
    with transaction.atomic():
        lock_workers()
        with pytest.raises(RuntimeError):
            shot_system_sweep.open_shot(submission.asset.project_id, submission.pk, 1)


def test_an_error_in_one_shot_does_not_break_the_heartbeat(split_farm, monkeypatch,
                                                           django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: the worker gets its answer (200) and the next sweep opens the shot."""
    submission, (win, win_client), (lin, _client) = split_farm
    unseen(lin, 11)

    def broken(*_args):
        raise RuntimeError('boom')

    with monkeypatch.context() as patched:
        patched.setattr(shot_system_sweep, 'open_shot', broken)
        beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == KEPT
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == OPEN


def test_many_heartbeats_make_one_sweep(split_farm, monkeypatch):
    """#751: at most one sweep per interval and set of builds in a process, however many workers there are."""
    submission, _win, _lin = split_farm
    builds = [split_pieces(submission)[0].engine_build]
    monkeypatch.setattr(shot_system_sweep, 'SWEEP_INTERVAL_S', 3600)
    assert [_sweep_reads(builds) > 0 for _beat in range(3)] == [True, False, False]
    assert _sweep_reads(['5.7.0-1']) == 1                     # another machine's builds wait for nobody
