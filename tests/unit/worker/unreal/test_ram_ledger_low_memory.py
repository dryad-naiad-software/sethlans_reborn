# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The RAM ledger's part of low main memory (#803): which claim is the younger one, the one decision to stop it, and
the time after it in which no second Unreal job is taken.
"""
import pytest

from ._low_memory import Pair


@pytest.fixture
def pair():
    return Pair()


def test_the_younger_is_the_last_claim_in_a_launch(pair):
    """#803: by the order of the claims, whatever is published or launched again later."""
    ledger = pair.ledger
    ledger.register('third', 1, 1)   # not launched yet
    ledger.launch_ended('older')
    ledger.launch_started('older')
    ledger.set_need('older', 5, 5)
    assert [ledger.is_younger(claim) for claim in ('older', 'younger', 'third', 'gone')] == [False, True, False, False]
    ledger.launch_started('third')
    assert [ledger.is_younger(claim) for claim in ('older', 'younger', 'third')] == [False, False, True]


def test_a_job_whose_figures_stopped_is_no_neighbour(pair):
    """#803: another launch counts while its figures are at most five seconds old."""
    pair.clock.now += 5.0
    pair.publish('younger')
    assert pair.ledger.is_younger('younger')
    pair.clock.now += 0.1
    assert not pair.ledger.is_younger('younger') and not pair.ledger.claim_stop('younger')
    assert not pair.ledger.second_held()


def test_only_one_of_two_jobs_is_ever_stopped(pair):
    """#803: the stopped one stays in its launch until its processes are gone."""
    assert (pair.ledger.claim_stop('older'), pair.ledger.claim_stop('younger')) == (False, True)
    pair.publish('older')
    assert not pair.ledger.claim_stop('older')
    pair.ledger.launch_ended('younger')
    assert not pair.ledger.claim_stop('older')


def test_the_hold_lasts_as_long_as_the_neighbour_and_half_an_hour(pair):
    """#803."""
    pair.ledger.claim_stop('younger')
    pair.ledger.unregister('younger')
    pair.clock.now += 5 * 3600.0
    assert pair.ledger.second_held()   # the neighbour still runs
    pair.ledger.unregister('older')
    pair.ledger.register('next', 1, 1)
    assert not pair.ledger.second_held()


def test_the_hold_outlasts_a_neighbour_that_ends_at_once(pair):
    """#803."""
    pair.ledger.claim_stop('younger')
    pair.ledger.unregister('younger')
    pair.ledger.unregister('older')
    assert not pair.ledger.second_held()   # a job alone is never held
    pair.ledger.register('next', 1, 1)
    pair.clock.now += 1799.0
    assert pair.ledger.second_held()
    pair.clock.now += 1.0
    assert not pair.ledger.second_held()


def test_a_blender_job_is_no_neighbour(pair):
    """#803: the hold is about two Unreal jobs."""
    pair.ledger.claim_stop('younger')
    for claim in ('older', 'younger'):
        pair.ledger.unregister(claim)
    pair.ledger.register_blender(5)
    assert pair.ledger.has_claims() and not pair.ledger.second_held()
