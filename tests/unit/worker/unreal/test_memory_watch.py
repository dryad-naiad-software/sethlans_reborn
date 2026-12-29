# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Main memory while two Unreal jobs run (#803): the younger one is ended when RAM or commit headroom stays under its
floor for ten seconds; never one that runs alone, never the older one, never for a dip or a figure that is missing.
"""
import logging

import pytest

from sethlans_worker_agent.unreal_executor import memory_watch, reserve_local
from sethlans_worker_agent.unreal_executor.runner_ram import RamTarget

from ._low_memory import PLENTY, SETTINGS, Pair


@pytest.fixture
def pair():
    return Pair()


class TestLow:

    @pytest.mark.parametrize('ram, commit, words', [(2047, PLENTY, '2047 MB of RAM left'),
                                                    (PLENTY, 2047, '2047 MB of commit left'),
                                                    (PLENTY, -300, '0 MB of commit left')])
    def test_ten_seconds_under_a_floor_end_the_younger_job(self, pair, ram, commit, words):
        """#803."""
        pair.memory.ram, pair.memory.commit = ram, commit
        message, seconds = pair.rounds(pair.watch(), 60)
        assert seconds == 10 and words in message and 'low for 10 s' in message
        assert pair.ledger.second_held()

    def test_exactly_the_floor_is_enough_memory(self, pair):
        """#803."""
        pair.memory.ram = pair.memory.commit = 2048
        assert pair.rounds(pair.watch(), 60) == ('', 60)

    def test_one_good_reading_starts_over(self, pair):
        """#803: a program that starts, a burst of shader compile workers."""
        watch = pair.watch()
        for _ in range(4):
            pair.memory.ram = 100
            assert pair.rounds(watch, 9) == ('', 9)
            pair.memory.ram = PLENTY
            assert pair.rounds(watch, 1) == ('', 1)
        assert not pair.ledger.second_held()

    def test_two_readings_far_apart_are_not_enough(self, pair):
        """#803: rounds that come late say little about the time between them."""
        pair.memory.ram = 100
        watch = pair.watch()
        for _ in range(2):
            pair.publish('older', 'younger')
            assert watch.low(pair.clock.now) == ''
            pair.clock.now += 30.0


class TestWhoIsEnded:

    def test_the_older_job_and_a_job_alone_are_never_ended(self, pair):
        """#803."""
        pair.memory.ram = 0
        assert pair.rounds(pair.watch('older'), 60) == ('', 60)
        alone = Pair(claims=('only',))
        alone.memory.ram = 0
        assert alone.rounds(alone.watch('only'), 60, publishing=('only',)) == ('', 60)

    def test_nothing_is_ended_beside_a_job_between_its_launches(self, pair):
        """#803: it only unpacks or uploads and holds no Unreal memory."""
        pair.memory.ram = 0
        pair.ledger.launch_ended('older')
        assert pair.rounds(pair.watch(), 60) == ('', 60)

    def test_nothing_is_ended_while_the_older_job_is_in_its_exit_wait(self, pair):
        """#803: its loop has ended (nothing published) but it still counts as in a launch; its memory comes back."""
        watch = pair.watch()
        pair.memory.ram = 0
        assert pair.rounds(watch, 5) == ('', 5)
        assert pair.rounds(watch, 60, publishing=('younger',)) == ('', 60)
        assert pair.ledger.snapshot()['older'].in_launch and not pair.ledger.second_held()

    def test_a_refused_decision_starts_over(self, pair, monkeypatch):
        """#803: the other job ended between the reading and the decision."""
        pair.memory.ram = 0
        watch = pair.watch()
        with monkeypatch.context() as patch:
            patch.setattr(pair.ledger, 'claim_stop', lambda claim_id: False)
            assert pair.rounds(watch, 11) == ('', 11)
        assert pair.rounds(watch, 60)[1] == 10


class TestFigures:

    @pytest.mark.parametrize('failing', ['ram', 'commit'])
    def test_a_figure_that_cannot_be_read_ends_nothing(self, pair, failing, caplog):
        """#803; said once."""
        setattr(pair.memory, failing, OSError('refused'))
        with caplog.at_level(logging.WARNING, logger=memory_watch.__name__):
            assert pair.rounds(pair.watch(), 60) == ('', 60)
        assert caplog.text.count('OSError: refused') == 1

    @pytest.mark.parametrize('settings, ram, commit, ended', [
        ({'ram_reserve_mb': 0}, 0, PLENTY, False), ({'commit_reserve_mb': 0}, PLENTY, -5, False),
        ({'ram_reserve_mb': 1000}, 499, PLENTY, True), ({'ram_reserve_mb': 1000}, 500, PLENTY, False),
        ({'commit_reserve_mb': 1000}, PLENTY, 249, True), ({'commit_reserve_mb': 1000}, PLENTY, 250, False)])
    def test_the_floors_stay_below_what_the_claim_check_leaves(self, pair, settings, ram, commit, ended):
        """#803: a pair the claim check let in with its reserves left is not ended for that."""
        pair.memory.ram, pair.memory.commit = ram, commit
        watch = pair.watch(settings=reserve_local.RamSettings(**{**SETTINGS.__dict__, **settings}))
        assert bool(pair.rounds(watch, 30)[0]) is ended


def test_a_launch_without_a_ledger_has_no_watch(pair):
    """#803."""
    assert memory_watch.for_launch(None) is None
    assert memory_watch.for_launch(RamTarget(pair.ledger, 'younger')).low(0.0) == ''
