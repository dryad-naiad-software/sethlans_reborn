# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the time budget of the start sweep's steps 3-5 (video-output
VO-DEL-6, concurrency review N1): once it is spent, what is not yet looked
at is counted in ``left`` and left for the next start, so a large media
folder never holds the server start past the launcher's health wait.

No sleeps: ``SWEEP_SECONDS = 0`` spends the budget at once, and a fake
clock spends it part-way.  Files are real in a temporary ``MEDIA_ROOT``;
the database reads are mocked (``_media_sweep_helpers``).
"""

import os
import time

import pytest

from tests.unit.manager import _media_sweep_helpers as sweep
from tests.unit.manager._media_sweep_helpers import GONE, LIVE, YOUNG, age, make
from workers.services import media_remove, media_sweep, media_sweep_files
from workers.services.media_sweep_age import SweepBudget, may_remove_folder

SECOND = '4d5e6f70-8192-4d6e-9fa0-2b1c0d9e8f70'
THIRD = '5e6f7081-92a3-4e7f-a0b1-3c2d1e0f9a81'


@pytest.fixture
def media(settings, tmp_path):
    return sweep.make_media(settings, tmp_path)


@pytest.fixture
def orm(mocker):
    return sweep.mock_orm(mocker)


def test_budget_is_spent_at_its_end_on_the_given_clock():
    """VO-DEL-6, concurrency review N1: the budget runs on the clock it is given and is spent from its end on."""
    ticks = iter([100.0, 159.9, 160.0])
    budget = SweepBudget(60, clock=lambda: next(ticks))

    assert [budget.spent(), budget.spent()] == [False, True]
    budget.skip(2)
    assert budget.left == 2


def test_a_spent_budget_leaves_steps_3_to_5_for_the_next_start(media, orm, monkeypatch):
    """VO-DEL-6, concurrency review N1: with the budget spent, step 3 removes no old unknown folder and counts
    each (a young one is not counted), step 4 stops before the live project's old orphan and counts the
    project, step 5 gets the same budget, and the summary carries every count in ``left``."""
    monkeypatch.setattr(media_sweep, 'SWEEP_SECONDS', 0)
    orm.versions.side_effect = lambda budget: budget.skip(4) or 0
    old = [f'assets/{GONE}/scene.blend', f'sequences/{GONE}/0000001.png', f'assets/{LIVE}/old.png']
    kept = make(media, *old, f'assets/{YOUNG}/young.png')
    age(media, *old, f'assets/{GONE}', f'sequences/{GONE}')

    result = media_sweep.sweep_at_start()

    assert result == {'build_root': True, 'folders': 0, 'files': 0, 'versions': 0, 'left': 2 + 1 + 4}
    assert all(path.is_file() for path in kept)
    assert isinstance(orm.versions.call_args.args[0], SweepBudget)


def test_a_folder_not_looked_through_in_time_is_left(media):
    """#927: looking for the newest file in an old folder counts against the time limit; when it runs out there,
    the folder is left for the next start, neither removed nor counted as kept."""
    names = [f'assets/{GONE}/{number}.png' for number in range(3)]
    make(media, *names)
    age(media, *names, f'assets/{GONE}')
    folder = media / 'assets' / GONE
    ticks = iter([0.0, 0.0, 0.0, 1.0])
    budget = SweepBudget(1, clock=lambda: next(ticks))

    assert may_remove_folder(str(folder), 'x', os.lstat(folder), time.time(), budget) is False

    assert (budget.left, budget.kept_folders) == (1, set())


def test_orphan_files_stop_where_the_budget_runs_out(media, orm, mocker):
    """VO-DEL-6 step 4, concurrency review N1: the first project's orphan goes; the budget runs out at the
    second project's, so that project and every one after it are counted as left, the third not walked."""
    names = [f'assets/{project}/old.png' for project in (LIVE, SECOND, THIRD)]
    make(media, *names)
    age(media, *names)
    live = [(project, os.lstat(media / 'assets' / project)) for project in (LIVE, SECOND, THIRD)]
    ticks = iter([0.0, 0.0, 1.0])
    budget = SweepBudget(1, clock=lambda: next(ticks))
    removal = mocker.spy(media_remove, 'remove_file')

    assert media_sweep_files.remove_orphan_files(os.path.realpath(media), live, budget) == 1

    assert budget.left == 2
    assert [call.args for call in removal.call_args_list] == [(f'assets/{LIVE}/old.png',)]
    assert (media / 'assets' / SECOND / 'old.png').is_file() and (media / 'assets' / THIRD / 'old.png').is_file()
