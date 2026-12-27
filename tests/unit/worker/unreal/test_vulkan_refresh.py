# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The card map for the offer: made at the start and again while a card is missing (UL-CARD-1, UL-CARD-3)."""
import threading

import pytest

from sethlans_worker_agent.cards import unreal_cards, vulkan_map, vulkan_state
from sethlans_worker_agent.unreal_executor import launch_env, profile_leftovers, user_state, vulkan_refresh
from tests._unreal_system import LINUX, WINDOWS, pin_system

from ._linux_cards import CARD, GOOD_MAP, WITHOUT_CARD

CACHE = '/srv/uecache'


class Steps(list):
    """What one map did, in order; ``map`` is what the child answers."""
    map = GOOD_MAP


@pytest.fixture(autouse=True)
def steps(monkeypatch):
    pin_system(monkeypatch, LINUX)
    unreal_cards.reset_for_tests()
    found = Steps()
    monkeypatch.setattr(vulkan_refresh, '_ticked_keys', lambda: (CARD,))
    monkeypatch.setattr(user_state, 'missing_folders', lambda profile: ('home',))
    monkeypatch.setattr(user_state, 'repair_profile', lambda profile, trash: found.append('folders'))
    monkeypatch.setattr(profile_leftovers, 'remove', lambda profile, trash: found.append('clean') or '')
    monkeypatch.setattr(vulkan_map, 'make', lambda env, cwd: found.append((env, cwd)) or found.map)
    yield found
    vulkan_refresh.reset_for_tests()
    unreal_cards.reset_for_tests()


def test_one_map_for_the_first_slot_s_profile_then_none_while_all_is_well(steps):
    """UL-CARD-1, UL-CARD-2: in the environment a start gets, after an earlier project's settings are gone."""
    vulkan_refresh.refresh(CACHE)
    vulkan_refresh.refresh(CACHE)
    assert steps == ['folders', 'clean', (launch_env.build(f'{CACHE}/ueprofile'), CACHE)]
    assert steps[2][0]['HOME'] == f'{CACHE}/ueprofile/home' and not vulkan_state.why_not(CARD)


def test_a_missing_card_is_asked_for_again_a_minute_later(steps, monkeypatch):
    """UL-CARD-3: it comes back by itself."""
    now = [100.0]
    monkeypatch.setattr(vulkan_refresh.time, 'monotonic', lambda: now[0])
    steps.map = WITHOUT_CARD
    vulkan_refresh.refresh(CACHE)
    assert vulkan_state.why_not(CARD)
    steps.map = GOOD_MAP
    now[0] += vulkan_state.REFRESH_SECONDS - 1
    vulkan_refresh.refresh(CACHE)
    assert vulkan_state.why_not(CARD)
    now[0] += 1
    vulkan_refresh.refresh(CACHE)
    assert not vulkan_state.why_not(CARD)


@pytest.mark.parametrize('broken', ['folders', 'clean'])
def test_no_driver_is_loaded_in_a_profile_that_is_not_clean(steps, monkeypatch, broken):
    """UL-CARD-3: a driver setting of an earlier project would run in the child; the card stays out."""
    def fail(profile, trash):
        raise OSError('no')
    if broken == 'folders':
        monkeypatch.setattr(user_state, 'repair_profile', fail)
    else:
        monkeypatch.setattr(profile_leftovers, 'remove', lambda profile, trash: 'could not move x')
    vulkan_refresh.refresh(CACHE)
    assert vulkan_state.why_not(CARD) == vulkan_map.FAILED and not [step for step in steps if isinstance(step, tuple)]


def test_the_thread_makes_the_first_map_and_ends(steps):
    """UL-CARD-1: beside the caller, who may wait for it; a second start changes nothing."""
    vulkan_refresh.start(CACHE)
    vulkan_refresh.start(CACHE)
    vulkan_refresh.wait_for_first(5)
    assert not vulkan_state.why_not(CARD) and len(steps) == 3
    assert [t.name for t in threading.enumerate()].count('unreal-vulkan-map') == 1
    vulkan_refresh.reset_for_tests()
    assert 'unreal-vulkan-map' not in [t.name for t in threading.enumerate()]


def test_an_error_does_not_end_the_thread(steps, monkeypatch):
    """UL-CARD-3: without the thread a card would never come back."""
    monkeypatch.setattr(vulkan_refresh, 'CHECK_SECONDS', 0.005)
    second = threading.Event()
    answers = iter([RuntimeError('once')])

    def ticked():
        for error in answers:
            raise error
        second.set()
        return (CARD,)
    monkeypatch.setattr(vulkan_refresh, '_ticked_keys', ticked)
    vulkan_refresh.start(CACHE)
    assert second.wait(5)


def test_nothing_happens_where_cards_have_dxgi_numbers(steps, monkeypatch):
    """UL-WIN-1: no thread and no child on Windows."""
    pin_system(monkeypatch, WINDOWS)
    vulkan_refresh.start('D:\\ue')
    vulkan_refresh.wait_for_first(5)
    assert vulkan_refresh._running is None and not steps
