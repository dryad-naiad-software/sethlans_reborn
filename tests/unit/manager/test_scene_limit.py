# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-6: the first check's arithmetic and who it applies to (no database)."""
import pytest

from workers.refusals import Refusal
from workers.services import scene_limit

GB = scene_limit.BYTES_PER_GB


@pytest.fixture
def limited(monkeypatch):
    """A limited person with a limit of 2 GB and 1 GB used; ``calls`` counts the sums read."""
    calls = []
    monkeypatch.setattr(scene_limit, '_is_limited', lambda user: True)
    monkeypatch.setattr(scene_limit, 'limit_gb', lambda: 2)
    monkeypatch.setattr(scene_limit, 'used_bytes', lambda user: calls.append(user) or GB)
    return calls


def test_the_early_check_takes_the_form_overhead_off_the_content_length(limited):
    """UR-DO-6: exactly the room left passes; one byte more is refused."""
    scene_limit.check_early(object(), GB + scene_limit.FORM_OVERHEAD)
    with pytest.raises(Refusal) as refusal:
        scene_limit.check_early(object(), GB + scene_limit.FORM_OVERHEAD + 1)
    assert (refusal.value.status_code, str(refusal.value.detail['code'])) == (400, 'scene_limit')
    assert '2 GB' in str(refusal.value.detail['detail'])


@pytest.mark.parametrize('length', [None, '', 'abc', '0', str(scene_limit.FORM_OVERHEAD), '-5'])
def test_a_body_with_no_room_for_a_file_is_not_checked(limited, length):
    """UR-DO-6: no or bad ``Content-Length``, or a body no bigger than the overhead, reads no sum."""
    scene_limit.check_early(object(), length)
    assert limited == []


def test_who_is_not_limited_is_not_checked(monkeypatch):
    """UR-DO-6: an admin, or a caller who is not a person, is exempt."""
    monkeypatch.setattr(scene_limit, 'limit_gb', lambda: pytest.fail('the limit was read'))
    monkeypatch.setattr(scene_limit, '_is_limited', lambda user: False)
    scene_limit.check_early(object(), 100 * GB)
    scene_limit.check_size(object(), 100 * GB)


def test_no_limit_refuses_nothing(monkeypatch):
    """UR-DO-6: with no limit set a huge file passes both early checks."""
    monkeypatch.setattr(scene_limit, '_is_limited', lambda user: True)
    monkeypatch.setattr(scene_limit, 'limit_gb', lambda: None)
    scene_limit.check_early(object(), 100 * GB)
    scene_limit.check_size(object(), 100 * GB)
