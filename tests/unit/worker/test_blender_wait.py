# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""When version sync tries a Blender install: back-off and the sliding manager wait (BS-WK-9, BS-WK-10).

``blender_wait`` with an injected clock (``_clock``) and ``blender_install.install`` faked: no sleep, no
network. The worker conftest resets the tables around every test.
"""
import types

import pytest

from sethlans_worker_agent import agent_shutdown, blender_install, blender_wait

VERSION = '4.5.8'
Outcome = blender_install.InstallOutcome


@pytest.fixture
def clock(monkeypatch):
    now = types.SimpleNamespace(t=1000.0)
    monkeypatch.setattr(blender_wait, '_clock', lambda: now.t)
    return now


@pytest.fixture
def install(mocker):
    """``blender_install.install``; each test sets ``return_value``."""
    return mocker.patch.object(blender_install, 'install')


def _result(outcome, state=None, retry_after=None):
    return blender_install.InstallResult(outcome, exe_path='/b' if outcome is Outcome.INSTALLED else None,
                                         manager_state=state, retry_after=retry_after)


def _asks_after(clock, install, delay):
    """Not asked just before ``delay`` s from now, asked at ``delay`` s; the clock is left there."""
    start, calls = clock.t, install.call_count
    clock.t = start + delay - 0.001
    assert blender_wait.attempt(VERSION) is None
    assert install.call_count == calls  # still waiting: not asked
    clock.t = start + delay
    result = blender_wait.attempt(VERSION)
    assert install.call_count == calls + 1
    return result


class TestBackoff:

    def test_a_failure_puts_the_version_in_back_off_until_cleared(self, clock):
        """BS-WK-9 (moved from version_sync): a recorded failure skips the version; clearing it (or clearing
        an unknown version) leaves it free to try."""
        assert blender_wait.is_in_backoff(VERSION) is False
        blender_wait.record_failure(VERSION)
        assert blender_wait.skip_reason(VERSION) == "in backoff period"

        blender_wait.clear_failure(VERSION)
        blender_wait.clear_failure('9.9.9')

        assert blender_wait.skip_reason(VERSION) is None

    @pytest.mark.parametrize('failures, delay', [(1, 120), (2, 240), (5, 1800)], ids=['first', 'second', 'capped'])
    def test_the_delay_doubles_and_is_capped_at_30_minutes(self, clock, failures, delay):
        """BS-WK-9 (unchanged rule): ``min(60 * 2**attempts, 1800)`` s after the last failure."""
        for _ in range(failures):
            blender_wait.record_failure(VERSION)
        start = clock.t

        clock.t = start + delay - 0.001
        assert blender_wait.is_in_backoff(VERSION) is True
        clock.t = start + delay
        assert blender_wait.is_in_backoff(VERSION) is False


class TestManagerWait:

    def test_the_delay_slides_5_10_20_40_then_60_s_and_ready_clears_it(self, clock, install):
        """BS-WK-10 (sliding wait): a ``fetching`` answer returns at once with no failure; the manager is
        asked again after 5, 10, 20, 40, then 60 s for every later ask (never sooner); a ``ready`` answer then
        installs and clears the entry."""
        install.return_value = _result(Outcome.WAITING, 'fetching')

        assert blender_wait.attempt(VERSION) is None
        install.assert_called_once_with(VERSION, blocking=False, stop=agent_shutdown._shutdown_event,
                                        wait_for_manager=True)
        assert blender_wait.is_in_backoff(VERSION) is False  # a wait is not a failure (BS-WK-9)

        for delay in (5, 10, 20, 40, 60):
            _asks_after(clock, install, delay)
        install.return_value = _result(Outcome.INSTALLED, 'ready')
        assert _asks_after(clock, install, 60) is True  # capped at 60 s

        assert blender_wait.skip_reason(VERSION) is None
        assert blender_wait._waits == {}

    def test_a_changed_answer_starts_the_slide_again(self, clock, install):
        """After ``queued`` answers at 5 and 10 s, a ``fetching`` answer sets the next ask 5 s on; the
        30 min limit still counts from the first answer."""
        install.return_value = _result(Outcome.WAITING, 'queued')
        start = clock.t
        blender_wait.attempt(VERSION)
        _asks_after(clock, install, 5)
        install.return_value = _result(Outcome.WAITING, 'fetching')
        _asks_after(clock, install, 10)  # answered "fetching": the slide starts again

        _asks_after(clock, install, 5)

        assert blender_wait._waits[VERSION].first_answer == start

    @pytest.mark.parametrize('hint', [2, 7, 60])
    def test_the_managers_hint_sets_the_next_ask_and_keeps_the_slide(self, clock, install, hint):
        """A ``retry_after`` hint is the next delay, even below the first step; a hinted ask does not
        move the slide, so the next unhinted ask is 5 s on."""
        install.return_value = _result(Outcome.WAITING, 'fetching', retry_after=hint)
        blender_wait.attempt(VERSION)
        _asks_after(clock, install, hint)
        install.return_value = _result(Outcome.WAITING, 'fetching')
        _asks_after(clock, install, hint)

        _asks_after(clock, install, 5)

    @pytest.mark.parametrize('hint, delay', [(1, 2), (0, 2), (-5, 2), (61, 60), (3600, 60)],
                             ids=['hint-1', 'hint-0', 'hint-negative', 'hint-61', 'hint-hour'])
    def test_a_hint_outside_2_to_60_s_is_clamped(self, hint, delay):
        """A hint outside 2-60 s (``blender_from_manager`` sends none) is clamped, never trusted beyond
        it."""
        assert blender_wait.next_delay(0, hint) == delay

    @pytest.mark.parametrize('ask_at, waits', [(1799, True), (1800, False)], ids=['29m59s', '30m'])
    def test_after_30_minutes_of_fetching_the_next_attempt_goes_online(self, clock, install, ask_at, waits):
        """BS-WK-10: with the manager still fetching, the attempt 30 min after its first answer no
        longer waits (``wait_for_manager=False``: the install goes online) and its success clears the entry."""
        install.return_value = _result(Outcome.WAITING, 'fetching')
        start = clock.t
        blender_wait.attempt(VERSION)
        clock.t = start + ask_at - 10
        blender_wait.attempt(VERSION)  # the second ask (step 10 s): next ask at ``ask_at``

        clock.t = start + ask_at
        install.return_value = _result(Outcome.INSTALLED)
        assert blender_wait.attempt(VERSION) is True

        assert install.call_count == 3
        assert install.call_args.kwargs['wait_for_manager'] is waits
        assert blender_wait._waits == {}

    def test_a_version_leaving_the_download_actions_waits_no_more(self, clock):
        """BS-WK-10: ``keep_waits`` drops the wait of every version no longer to download."""
        blender_wait.record_wait(VERSION)
        blender_wait.record_wait('4.2.19')

        blender_wait.keep_waits(['4.2.19'])

        assert (blender_wait.is_waiting(VERSION), blender_wait.is_waiting('4.2.19')) == (False, True)

    @pytest.mark.parametrize('next_asks, normal, wait', [
        ([], 30, 30),
        ([5], 30, 5),
        ([20, 5], 30, 5),
        ([40], 30, 30),
        ([0.5], 30, 2),
        ([-1], 30, 30),
        ([5], 1, 1),
    ], ids=['no-wait', 'due-in-5s', 'earliest-of-two', 'due-after-normal', 'floored-at-2s', 'ask-passed',
            'normal-below-floor'])
    def test_the_loop_waits_until_the_earliest_next_ask(self, clock, next_asks, normal, wait):
        """The main loop's wait is the normal one cut to the earliest next ask still ahead, never below
        2 s unless the normal wait is; an ask that has passed (kept by a back-off or a busy worker) does not
        shorten it."""
        for i, ahead in enumerate(next_asks):
            blender_wait._waits[f'4.{i}.0'] = blender_wait._Wait(first_answer=clock.t, next_ask=clock.t + ahead)

        assert blender_wait.loop_wait(normal) == pytest.approx(wait)

    def test_waiting_versions_lists_only_versions_whose_next_ask_has_not_come(self, clock):
        """#329: the registration log says "waiting" only for versions waiting now; one whose next ask has
        passed (e.g. it went online after 30 min and failed) is not listed."""
        blender_wait.record_wait(VERSION)
        clock.t += 30
        blender_wait.record_wait('4.2.19')

        clock.t += 2  # VERSION's next ask (5 s) has come; 4.2.19's has not

        assert blender_wait.waiting_versions() == ['4.2.19']


class TestInstallIsDue:
    """#777: whether a busy worker should make room for the install of a version."""

    @pytest.fixture
    def ask(self, mocker):
        mocker.patch.object(blender_wait, 'current_platform_id', return_value='linux-x64')
        return mocker.patch.object(blender_wait.blender_from_manager, 'ask_state')

    @pytest.mark.parametrize('state', ['ready', 'failed', 'not_wanted'])
    def test_an_answer_that_ends_the_wait_makes_it_due(self, clock, ask, state):
        """#777: ready, or the manager cannot supply it (the install then goes online)."""
        ask.return_value = (state, None)
        assert blender_wait.install_is_due(VERSION) is True

    @pytest.mark.parametrize('state', ['fetching', None], ids=['fetching', 'no-usable-answer'])
    def test_no_final_answer_is_asked_again_at_the_sliding_pace_and_ends_after_30_min(self, clock, ask, state):
        """#777: as for an idle worker: asked again after 5 s, then 10 s; after 30 min due without an ask."""
        start = clock.t
        ask.return_value = (state, None)
        for at, asks in ((0, 1), (4.9, 1), (5, 2), (14.9, 2), (15, 3)):
            clock.t = start + at
            assert blender_wait.install_is_due(VERSION) is False
            assert ask.call_count == asks
        clock.t = start + blender_wait.MAX_WAIT_SECONDS
        assert blender_wait.install_is_due(VERSION) is True
        assert ask.call_count == 3

    @pytest.mark.parametrize('why', ['back-off', 'no-build-for-this-system', 'bad-version'])
    def test_an_install_that_would_not_be_tried_or_must_fail_is_not_due(self, clock, ask, mocker, why):
        """#777: nothing is asked and no job is held back for it."""
        if why == 'back-off':
            blender_wait.record_failure(VERSION)
        elif why == 'no-build-for-this-system':
            mocker.patch.object(blender_wait, 'current_platform_id', return_value=None)
        assert blender_wait.install_is_due('../x' if why == 'bad-version' else VERSION) is False
        ask.assert_not_called()
