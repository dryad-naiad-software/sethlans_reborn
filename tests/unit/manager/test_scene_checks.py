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


@pytest.mark.parametrize('request_, expected', [
    (_request(is_staff=True), False),
    (_request(is_staff=False), True),
    (_request(), True),
    (None, False),
], ids=['admin', 'not staff (a person or a worker)', 'no staff flag', 'no request (code, not a person)'])
def test_the_scene_checks_apply_to_everyone_but_admins(request_, expected):
    """UR-SC-3: an admin's scene is not checked; anyone else's is."""
    assert scene_checks_apply(request_) is expected


def test_the_worker_guard_is_off_until_a_project_has_an_owner():
    """UR-SC-4: ``job_needs_scene_guard`` is false for now."""
    assert job_needs_scene_guard(SimpleNamespace(pk=1)) is False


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
