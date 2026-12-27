# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a shot cut into several pieces is rendered on one operating system (#751, UL-MGR-1, UL-MGR-2).
"""

import pytest

from workers.models import Job
from workers.renderers.unreal_shot_system import OTHER_SYSTEM_MESSAGE
from workers.renderers.unreal_routing import unreal_claim_rejection

from ..unreal_helpers import caps, unreal_asset
from ..unreal_pilot_helpers import claim
from .sequence_helpers import poll_ids
from .system_helpers import (
    LINUX, NOTE, WINDOWS, fits, on_system, render, split_pieces, split_version, take, warnings_of,
)
from .submission_helpers import pieces_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def farm(admin_client, settings, tmp_path, worker_with_token, make_worker_client):
    """A version with a split shot, one Windows and one Linux machine that fit it."""
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    win, win_client = worker_with_token
    submission = split_version(admin_client, unreal_asset(), win, win_client)
    lin, lin_client, _token = make_worker_client('shot-linux')
    on_system(win, WINDOWS)
    on_system(lin, LINUX)
    fits(submission, win, lin)
    return submission, (win, win_client), (lin, lin_client)


def test_only_the_pieces_of_a_split_shot_are_marked(farm):
    """#751, UL-MGR-2: the short shot's piece is rendered alone, on any system."""
    submission, _win, _lin = farm
    assert [(p.start_frame, p.unreal_split_shot) for p in pieces_of(submission)] == [(0, 1), (2, 1), (4, 1), (6, None)]


@pytest.mark.parametrize('system, has_builds', [('windows', True), ('linux', True), ('', False)])
def test_a_machine_without_a_known_system_gets_no_unreal_work(farm, system, has_builds):
    """#751, UL-MGR-1."""
    submission, (win, client), _lin = farm
    on_system(win, system)
    assert win.has_unreal_build(caps()['installs'][0]['build']) is has_builds
    assert bool(poll_ids(client)) is has_builds
    assert claim(client, pieces_of(submission)[0], win).status_code == (200 if has_builds else 409)


@pytest.mark.parametrize('finish', [True, False], ids=['done', 'rendering'])
def test_the_first_piece_binds_the_shot(farm, finish):
    """#751, UL-MGR-2: the other system is not offered the rest and its claim is 409; the free piece stays open."""
    submission, (win, win_client), (lin, lin_client) = farm
    first, second, third, free = pieces_of(submission)
    (render if finish else take)(win_client, first, win)
    assert first.unreal_system == WINDOWS
    assert poll_ids(lin_client) == [free.pk]
    refused = claim(lin_client, second, lin)
    assert (refused.status_code, refused.data) == (409, {'error': OTHER_SYSTEM_MESSAGE})
    assert take(lin_client, free, lin).unreal_system == LINUX
    if not finish:
        first.refresh_from_db()
        Job.objects.filter(pk=first.pk).update(status='QUEUED', assigned_worker=None)
        assert set(poll_ids(lin_client)) == {first.pk, second.pk, third.pk}  # back in the queue: binds nothing
    else:
        assert set(poll_ids(win_client)) == {second.pk, third.pk}
        assert take(win_client, second, win).status == 'RENDERING'


def test_the_claim_checks_again_under_the_versions_lock(farm, monkeypatch):
    """#751, UL-MGR-2: a sibling claimed between the first checks and the lock still refuses the claim."""
    from workers.renderers import unreal_shot_system
    submission, (win, _win_client), (lin, lin_client) = farm
    first, second, _third = split_pieces(submission)
    real = unreal_shot_system.lock_parent

    def sibling_first(model, pk):
        Job.objects.filter(pk=first.pk).update(status='RENDERING', unreal_system=WINDOWS, assigned_worker=win)
        return real(model, pk)

    monkeypatch.setattr(unreal_shot_system, 'lock_parent', sibling_first)
    assert claim(lin_client, second, lin).status_code == 409
    second.refresh_from_db()
    assert (second.status, second.unreal_system) == ('QUEUED', '')


def test_a_piece_without_a_split_shot_takes_no_version_lock(farm, monkeypatch):
    """#751, UL-MGR-2: only a split piece costs the lock."""
    from workers.renderers import unreal_shot_system
    submission, _win, (lin, _client) = farm
    monkeypatch.setattr(unreal_shot_system, 'lock_parent', lambda *args: pytest.fail('locked'))
    assert unreal_claim_rejection(lin, pieces_of(submission)[-1]) is None


def test_rerendering_a_shot_keeps_its_system(admin_client, farm):
    """#751, UL-MGR-2: the DONE piece still binds the failed one."""
    submission, (win, win_client), (lin, lin_client) = farm
    first, second, third = split_pieces(submission)
    render(win_client, first, win)
    Job.objects.filter(pk__in=[second.pk, third.pk]).update(status='ERROR')
    from workers.services.sequence_status import refresh_submission
    refresh_submission(submission.pk)
    resp = admin_client.post(f'/api/sequence-submissions/{submission.pk}/shots/1/rerender/')
    assert resp.status_code == 200, resp.data
    second.refresh_from_db()
    assert second.status == 'QUEUED' and second.unreal_split_shot == 1
    assert claim(lin_client, second, lin).status_code == 409
    assert take(win_client, second, win).unreal_system == WINDOWS


def test_a_version_from_two_systems_says_so_once(farm):
    """#751, UL-MGR-2: different shots may come from different systems; the version has one information line."""
    submission, (win, win_client), (lin, lin_client) = farm
    first, second, _third, free = pieces_of(submission)
    render(lin_client, first, lin)
    assert NOTE not in warnings_of(submission)
    render(win_client, free, win)
    render(lin_client, second, lin)
    assert warnings_of(submission).count(NOTE) == 1
