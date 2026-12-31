# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a shot whose operating system has no machine left is opened to every system (#751, UL-MGR-3).

The farm of every test (``split_farm``): a Linux machine that rendered the first piece of the split shot and a
Windows machine that fits it too.  The sweep runs from the Windows machine's heartbeat.
"""

import math
from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Job, Project, SequenceFrame, SequenceSubmission, Worker
from workers.services import shot_system_sweep
from workers.views import stuck_jobs

from ..job_retry_helpers import fail_on, patch_error
from ..machine_test_helpers import pair_record
from ..unreal_helpers import card_key_of
from ..unreal_pilot_helpers import claim
from .sequence_helpers import poll_ids
from .submission_helpers import pieces_of
from .system_helpers import (
    KEPT, LINUX, OPEN, TWO_SYSTEMS, WINDOWS, beat, fits, is_split, not_ready, on_system, pair_of, render, report,
    set_state, split_pieces, take, unseen, warnings_of,
)

pytestmark = pytest.mark.django_db


def test_the_shot_is_finished_on_the_other_system(split_farm, django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: the only Linux machine fails a piece; Windows finishes the shot, nothing is rendered again."""
    submission, (win, win_client), (lin, lin_client) = split_farm
    first, second, third = split_pieces(submission)
    Job.objects.filter(pk=first.pk).update(status='QUEUED', unreal_system='')
    render(lin_client, first, lin)
    frames = list(SequenceFrame.objects.filter(job=first).order_by('pk').values())
    fail_on(lin, lin_client, second)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == KEPT                       # it can still take the third piece
    fail_on(lin, lin_client, third)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == OPEN
    assert {second.pk, third.pk} <= set(poll_ids(win_client))
    for piece in (second, third, pieces_of(submission)[-1]):
        render(win_client, piece, win)
    first.refresh_from_db()
    assert (first.status, first.unreal_system) == ('DONE', LINUX)
    assert list(SequenceFrame.objects.filter(job=first).order_by('pk').values()) == frames
    assert SequenceSubmission.objects.get(pk=submission.pk).status == 'DONE'
    assert warnings_of(submission).count(TWO_SYSTEMS) == 1


def _gone(lin, _submission):
    unseen(lin, 11)


def _switched_off(lin, _submission):
    report(lin, enabled=False, system=LINUX)


def _card_stopped(lin, _submission):
    report(lin, system=LINUX, stopped_cards=[card_key_of(0)])


def _asset_refused(lin, submission):
    report(lin, system=LINUX, refused_assets=[submission.asset_id])


def _hold(value):
    return lambda lin, _submission: Worker.objects.filter(pk=lin.pk).update(hold=value)


def _share_lost(lin, _submission):
    not_ready(lin, 11)
    report(lin, system=LINUX, reachable=False)


def _no_card_reading(lin, _submission):
    not_ready(lin, 11)
    Worker.objects.filter(pk=lin.pk).update(gpu_memory={})


def _another_share(lin, _submission):
    report(lin, system=LINUX, share=r'\\elsewhere.example\other')


def _failed_test(lin, submission):
    pair_of(lin, submission).update(current=False)
    pair_record(submission.asset, submission.piece_target_sha256, lin, pilot='ERROR')


def _state(**fields):
    return lambda lin, submission: set_state(submission, lin, **fields)


@pytest.mark.parametrize('cause', [
    pytest.param(_gone, id='not-heard-from'), pytest.param(_switched_off, id='unreal-off'),
    pytest.param(_card_stopped, id='card-stopped'), pytest.param(_asset_refused, id='project-refused'),
    pytest.param(_hold('paused'), id='paused'), pytest.param(_hold('outside_hours'), id='outside-hours'),
    pytest.param(_state(verdict='does_not_fit'), id='does-not-fit'), pytest.param(_failed_test, id='failed-test'),
    pytest.param(_share_lost, id='share-lost-11-minutes'), pytest.param(_no_card_reading, id='no-card-reading-11-minutes'),
    pytest.param(_another_share, id='another-share'),
])
def test_opened_when_the_last_machine_cannot_go_on(split_farm, cause, django_capture_on_commit_callbacks):
    """#751, UL-MGR-3."""
    submission, (win, win_client), (lin, _client) = split_farm
    cause(lin, submission)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == OPEN and TWO_SYSTEMS in warnings_of(submission)


def _reboot(_submission, _win, lin, _monkeypatch):
    unseen(lin, 5)
    report(lin, system=LINUX, reachable=False)


def _share_lost_5_minutes(_submission, _win, lin, _monkeypatch):
    not_ready(lin, 5)
    report(lin, system=LINUX, reachable=False)


def _not_tried(submission, _win, lin, _monkeypatch):
    pair_of(lin, submission).delete()


def _other_machine_refuses_the_project(submission, win, lin, _monkeypatch):
    unseen(lin, 11)
    report(win, refused_assets=[submission.asset_id])


def _manager_restart(_submission, _win, lin, monkeypatch):
    unseen(lin, 60)
    monkeypatch.setattr(shot_system_sweep, 'watch_started_at', lambda: timezone.now() - timedelta(minutes=3))


def _driver_retest(submission, _win, lin, _monkeypatch):
    set_state(submission, lin, stale_reason='driver_changed')


def _in_use(_submission, _win, lin, _monkeypatch):
    Worker.objects.filter(pk=lin.pk).update(hold='in_use')


def _rendering_sibling(submission, _win, lin, monkeypatch):
    # #890: the heartbeat's clean-up of stuck jobs, at most every 30 s per process, would first put the piece of
    # the silent machine back in the queue; then the shot is rightly opened.
    monkeypatch.setattr(stuck_jobs, '_last_stuck_check', math.inf)
    unseen(lin, 11)
    Job.objects.filter(pk=split_pieces(submission)[1].pk).update(
        status='RENDERING', assigned_worker=lin, unreal_system=LINUX, started_at=timezone.now())


def _no_other_machine_fits(submission, win, lin, _monkeypatch):
    unseen(lin, 11)
    set_state(submission, win, verdict='does_not_fit')


def _paused_project(submission, _win, lin, _monkeypatch):
    unseen(lin, 11)
    Project.objects.filter(pk=submission.asset.project_id).update(is_paused=True)


def _canceled_version(submission, _win, lin, _monkeypatch):
    unseen(lin, 11)
    SequenceSubmission.objects.filter(pk=submission.pk).update(cancel_requested=True)


@pytest.mark.parametrize('case', [
    _reboot, _manager_restart, _driver_retest, _in_use, _rendering_sibling, _no_other_machine_fits, _paused_project,
    _canceled_version, _share_lost_5_minutes, _not_tried, _other_machine_refuses_the_project,
], ids=lambda case: case.__name__.strip('_'))
def test_not_opened(split_farm, case, monkeypatch, django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: a machine that comes back soon, a piece that still renders, nobody to take over."""
    submission, (win, win_client), (lin, _client) = split_farm
    case(submission, win, lin, monkeypatch)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == KEPT and TWO_SYSTEMS not in warnings_of(submission)


def test_a_freed_piece_is_retried_by_either_system(split_farm, make_worker_client, django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: a freed piece binds nothing, so a second Windows and a new Linux machine may take it."""
    submission, (win, win_client), (lin, _client) = split_farm
    unseen(lin, 11)
    beat(win_client, win, django_capture_on_commit_callbacks)
    others = [make_worker_client(name)[:2] for name in ('sweep-linux-2', 'sweep-windows-2')]
    for (worker, _c), system in zip(others, (LINUX, WINDOWS)):
        on_system(worker, system)
        fits(submission, worker)
    _first, second, third = split_pieces(submission)
    take(win_client, third, win)
    patch_error(win_client, third)
    take(win_client, second, win)
    third.refresh_from_db()
    assert third.status == 'QUEUED' and claim(win_client, third, win).status_code == 409
    assert all(third.pk in poll_ids(client) for _worker, client in others)
    assert take(others[0][1], third, others[0][0]).unreal_system == LINUX


def test_opened_again_after_a_new_render_warns_once(admin_client, split_farm, django_capture_on_commit_callbacks):
    """#751, UL-MGR-3: a piece in ERROR keeps its mark; rendered again, the sweep looks at it afresh."""
    submission, (win, win_client), (lin, _client) = split_farm
    _first, second, third = split_pieces(submission)
    Job.objects.filter(pk=third.pk).update(status='ERROR')
    unseen(lin, 11)
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == [True, False, True]
    Job.objects.filter(pk=second.pk).update(status='ERROR')
    from workers.services.sequence_status import refresh_submission
    refresh_submission(submission.pk)
    resp = admin_client.post(f'/api/sequence-submissions/{submission.pk}/shots/1/rerender/')
    assert resp.status_code == 200, resp.data
    beat(win_client, win, django_capture_on_commit_callbacks)
    assert is_split(submission) == OPEN
    assert warnings_of(submission).count(TWO_SYSTEMS) == 1
