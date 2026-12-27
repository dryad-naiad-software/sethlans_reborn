# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: claims, results and the opening of a split shot at the same moment (#751, UL-MGR-2, UL-MGR-3).

Real threads, each with its own connection.  On MySQL and MariaDB the row locks meet and a wrong order shows as a
deadlock (1213) or a thread that never ends.  SQLite writes one transaction at a time, so there these tests only
show that one side wins and nothing is half done; the order itself is in ``test_shot_system_lock_order.py``.
"""

import threading

import pytest
from django.db import connections

from workers.models import Job, ManagerSettings
from workers.renderers import unreal_shot_system
from workers.services import shot_system_sweep

from ..sqlite_file_db import file_backed_sqlite
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import claim
from .submission_helpers import piece_body, post_piece, upload_all
from .system_helpers import (
    LINUX, TWO_SYSTEMS, WINDOWS, done, fits, is_split, on_system, split_pieces, split_version, take, unseen,
    warnings_of,
)

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def farm(transactional_db, admin_client, settings, tmp_path, worker_with_token, make_worker_client, monkeypatch):
    """``(submission, (windows, client), (linux, client))`` on a database that takes two writers."""
    ManagerSettings.objects.get_or_create(pk=1, defaults={'manager_id': 'm', 'enrollment_key': 'k'})
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    monkeypatch.setattr(shot_system_sweep, 'watch_started_at', lambda: None)
    win, win_client = worker_with_token
    submission = split_version(admin_client, unreal_asset(), win, win_client)
    lin, lin_client, _token = make_worker_client('race-linux')
    on_system(win, WINDOWS)
    on_system(lin, LINUX)
    fits(submission, win, lin)
    with file_backed_sqlite(tmp_path):
        yield submission, (win, win_client), (lin, lin_client)


def _together(*calls):
    """Run each call on its own thread after a barrier; their results."""
    barrier, results, errors = threading.Barrier(len(calls)), [None] * len(calls), []

    def target(index, call):
        try:
            barrier.wait(timeout=10)
            results[index] = call()
        except Exception as exc:  # reported below, so no thread dies silently
            errors.append(exc)
        finally:
            connections.close_all()

    threads = [threading.Thread(target=target, args=item, daemon=True) for item in enumerate(calls)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert not [thread for thread in threads if thread.is_alive()], "a thread is still running (deadlock?)"
    assert not errors, errors
    return results


def _systems(submission):
    return {piece.unreal_system for piece in split_pieces(submission) if piece.status in ('RENDERING', 'DONE')}


def test_two_systems_claim_two_pieces_of_one_shot(farm):
    """#751, UL-MGR-2: one gets its piece, the other 409."""
    submission, (win, win_client), (lin, lin_client) = farm
    first, second, _third = split_pieces(submission)
    codes = _together(lambda: claim(win_client, first, win).status_code,
                      lambda: claim(lin_client, second, lin).status_code)
    assert sorted(codes) == [200, 409]
    assert len(_systems(submission)) == 1


def test_a_claim_waits_for_one_that_already_looked_at_the_shot(farm, monkeypatch):
    """#751, UL-MGR-2: the first claim is stopped after it found the shot free; the second must wait, then lose.

    Without the locks around the look and the write both would see a free shot.
    """
    submission, (win, win_client), (lin, lin_client) = farm
    first, second, _third = split_pieces(submission)
    entered, release, calls = threading.Event(), threading.Event(), []
    real = unreal_shot_system._bound_elsewhere

    def held(*args):
        pieces = real(*args)
        calls.append(pieces.exists())
        if len(calls) == 1:
            entered.set()
            release.wait(10)
            return pieces.none()
        return pieces

    monkeypatch.setattr(unreal_shot_system, '_bound_elsewhere', held)
    codes, errors = {}, []

    def claiming(name, client, piece, worker):
        def target():
            try:
                codes[name] = claim(client, piece, worker).status_code
            except Exception as exc:  # reported below, so no thread dies silently
                errors.append(exc)
            finally:
                connections.close_all()
        return threading.Thread(target=target, daemon=True)

    one, two = claiming('first', win_client, first, win), claiming('second', lin_client, second, lin)
    one.start()
    assert entered.wait(10)
    two.start()
    two.join(0.5)
    waited = two.is_alive()
    release.set()
    for thread in (one, two):
        thread.join(60)
    assert waited and not errors, errors
    assert calls == [False, True] and codes == {'first': 200, 'second': 409}
    assert _systems(submission) == {WINDOWS}


def test_a_claim_and_a_result_of_the_same_shot(farm, make_worker_client):
    """#751, UL-MGR-2: both lock the version after their Job and Worker rows, so neither waits for ever."""
    submission, (win, win_client), _linux = farm
    other, other_client, _token = make_worker_client('race-windows-2')
    on_system(other, WINDOWS)
    fits(submission, other)
    first, second, _third = split_pieces(submission)
    take(win_client, first, win)
    upload_all(win_client, first)
    codes = _together(lambda: post_piece(win_client, first, piece_body(first)).status_code,
                      lambda: claim(other_client, second, other).status_code)
    assert codes == [200, 200]
    assert [piece.status for piece in split_pieces(submission)] == ['DONE', 'RENDERING', 'QUEUED']


def _open(submission):
    return lambda: shot_system_sweep.open_shot(submission.asset.project_id, submission.pk, 1)


def test_two_sweeps_at_once_open_the_shot_once(farm):
    """#751, UL-MGR-3: the second waits for the Job rows and finds no piece that still belongs to the shot."""
    submission, _windows, (lin, _client) = farm
    done(split_pieces(submission)[0], LINUX)
    unseen(lin, 11)
    assert sorted(_together(_open(submission), _open(submission))) == [0, 2]
    assert is_split(submission) == [True, False, False]
    assert warnings_of(submission).count(TWO_SYSTEMS) == 1


def test_a_claim_and_the_opening_at_the_same_time(farm):
    """#751, UL-MGR-3: a claim of the shot's own system wins and the shot stays, or it reads a free piece."""
    submission, _windows, (lin, lin_client) = farm
    first, second, _third = split_pieces(submission)
    done(first, LINUX)
    unseen(lin, 11)
    code, opened = _together(lambda: claim(lin_client, second, lin).status_code, _open(submission))
    assert code == 200
    assert Job.objects.get(pk=second.pk).unreal_system == LINUX
    assert (opened, is_split(submission)) in (
        (0, [True, True, True]), (2, [True, False, False]))
