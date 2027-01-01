# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The two decisions of ``workers.scene_checks`` and the refusal text (UR-SC-3, UR-SC-4)."""
from types import SimpleNamespace

import pytest

from workers.scene_checks import (
    NOT_READ, READ_OLD, job_needs_scene_guard, scene_check_error, scene_checks_apply, scene_outside_paths,
)


def _request(**user):
    return SimpleNamespace(user=SimpleNamespace(**user))


_ADMIN = {'is_staff': True, 'is_active': True}


@pytest.mark.parametrize('request_, expected', [
    (_request(**_ADMIN), False),
    (_request(is_staff=False, is_active=True), True),
    (_request(is_staff=True, is_active=True, worker_profile=object()), True),
    (_request(is_staff=True, is_active=False), True),
    (None, False),
], ids=['admin', 'person', 'worker (staff or not, never an admin)', 'inactive admin', 'no request (code, not a person)'])
def test_the_scene_checks_apply_to_everyone_but_admins(request_, expected):
    """UR-SC-3: an admin's scene is not checked; a person's and a worker's is; code is not."""
    assert scene_checks_apply(request_) is expected


def _job(owner, by_admin):
    return SimpleNamespace(asset=SimpleNamespace(project=SimpleNamespace(owner=owner), uploaded_by_admin=by_admin))


@pytest.mark.parametrize('owner, by_admin, expected', [
    (SimpleNamespace(**_ADMIN), True, False),
    (SimpleNamespace(**_ADMIN), False, True),
    (SimpleNamespace(is_staff=False, is_active=True), True, True),
    (SimpleNamespace(is_staff=True, is_active=False), True, True),
    (None, True, True),
], ids=['active admin, own upload', "active admin, not an admin's upload", 'person', 'inactive admin',
        'no owner (fail closed)'])
def test_the_worker_guard_runs_unless_an_admin_uploaded_and_owns_the_scene(owner, by_admin, expected):
    """UR-SC-4: false only for a scene an admin uploaded, in a project owned by an active admin."""
    assert job_needs_scene_guard(_job(owner, by_admin)) is expected


def _asset(status='ready', **info):
    if 'outside_files' in info:
        info.setdefault('outside_unchecked', 0)
    return SimpleNamespace(scene_status=status, scene_info=info or None)


def test_the_outside_paths_are_read_from_the_scene_info():
    """UR-SC-3: ``scene_outside_paths`` lists the paths; ``None`` when the scene was read without the list."""
    listed = {'outside_files': [{'path': 'a'}, {'path': 'b'}]}
    assert scene_outside_paths(_asset(**listed)) == ['a', 'b']
    assert scene_outside_paths(_asset(outside_files=[])) == []
    assert scene_outside_paths(_asset()) is None


@pytest.mark.parametrize('asset', [_asset('failed', outside_files=[]), _asset('choose', outside_files=[]),
                                   _asset(''), _asset('')], ids=['failed', 'choose', 'blank', 'blank, no info'])
def test_a_scene_that_is_not_ready_has_the_not_read_text(asset):
    """UR-SC-3: not ``ready`` is refused."""
    assert scene_check_error(asset) == NOT_READ


def test_a_scene_read_before_the_check_existed_must_be_uploaded_again():
    """UR-SC-3: a ready scene with no file list or no unchecked count says so, naming the fix."""
    assert scene_check_error(_asset()) == READ_OLD
    assert scene_check_error(SimpleNamespace(scene_status='ready', scene_info={'outside_files': []})) == READ_OLD
    assert 'upload it again' in READ_OLD and 'before' in READ_OLD


def test_a_read_that_could_not_check_everything_is_refused():
    """UR-SC-3: ``outside_unchecked`` above 0 (budget, strips, tiles) refuses the job."""
    asset = SimpleNamespace(scene_status='ready', scene_info={'outside_files': [], 'outside_unchecked': 2})
    assert 'could not be checked completely' in scene_check_error(asset)


def test_a_scene_with_no_outside_file_has_no_error():
    """UR-SC-3: a ready scene with an empty list passes."""
    assert scene_check_error(_asset(outside_files=[])) is None


def test_the_text_names_the_first_three_files_and_counts_the_rest():
    """UR-SC-3: the refusal names the items so the person can fix them."""
    files = [{'path': f'C:\\p{i}.png'} for i in range(5)]
    text = scene_check_error(_asset(outside_files=files))
    assert 'C:\\p0.png, C:\\p1.png, C:\\p2.png and 2 more' in text and 'p3' not in text
