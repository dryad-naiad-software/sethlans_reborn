# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The 202 ``retry_after`` hint and the runner's in-memory fetch progress (D10 sliding wait, BS-WK-10).

``retry_hint`` is pure (fixed clock values); ``progress`` is the module record with an injected clock.
No database.
"""
import pytest

from workers.services.blender_cache import progress, retry_hint, runner
from workers.services.blender_cache.progress import CHECKING, DOWNLOADING, LOOKING_UP, FetchProgress

PK, OTHER = 5, 6
NOW = 110.0


def _fp(phase, done=0, total=None, pk=PK, started=100.0):
    return FetchProgress(pk=pk, phase=phase, started=started, done=done, total=total)


@pytest.fixture(autouse=True)
def _no_record():
    progress.reset_for_tests()
    yield
    progress.reset_for_tests()


@pytest.mark.parametrize('answer, record, woke, hint', [
    ('fetching', _fp(CHECKING), False, 2),
    ('fetching', _fp(LOOKING_UP), False, 5),
    ('fetching', _fp(DOWNLOADING, done=25, total=100), False, 30),
    ('fetching', _fp(DOWNLOADING, done=0, total=100), False, 15),
    ('fetching', _fp(DOWNLOADING, done=25, total=None), False, 15),
    ('fetching', _fp(DOWNLOADING, done=100, total=100), False, 2),
    ('fetching', None, False, 15),
    ('fetching', _fp(CHECKING, pk=OTHER), False, 15),
    ('queued', None, True, 3),
    ('queued', None, False, 15),
    ('queued', _fp(DOWNLOADING, done=25, total=100, pk=OTHER), False, 30),
    ('queued', _fp(CHECKING, pk=OTHER), False, 2),
], ids=[
    'fetching-checking-file-in-place', 'fetching-reading-release-list', 'fetching-quarter-done-in-10s',
    'fetching-no-bytes-yet', 'fetching-no-declared-total', 'fetching-all-bytes-in', 'fetching-no-record',
    'fetching-record-of-another-row', 'queued-this-ask-woke-the-runner', 'queued-idle-runner-not-woken',
    'queued-behind-another-download', 'queued-behind-another-check',
])
def test_the_hint_follows_what_the_runner_is_doing(answer, record, woke, hint):
    """D10 sliding wait, BS-WK-10: checking a file in place is short, a download is estimated from its
    progress, the ask that woke an idle runner is short (it claims the row at once), a queued row behind
    another fetch waits for it, and anything not known (no record, no bytes or no total, an idle runner
    this ask did not wake) is the middle value 15 s."""
    assert retry_hint.retry_after_seconds(answer, PK, record, NOW, woke) == hint


@pytest.mark.parametrize('done, total, elapsed, hint', [
    (1, 10 ** 9, 10.0, 60),
    (99, 100, 1.0, 2),
    (50, 100, 20.5, 21),
], ids=['slow-download-clamped-to-60', 'nearly-done-clamped-to-2', 'remaining-rounded-up'])
def test_a_download_estimate_is_rounded_up_and_clamped(done, total, elapsed, hint):
    """D10 sliding wait: remaining = (total - done) * elapsed / done, rounded up to whole seconds, 2-60."""
    record = _fp(DOWNLOADING, done=done, total=total, started=NOW - elapsed)
    assert retry_hint.retry_after_seconds('fetching', PK, record, NOW) == hint


def test_the_record_follows_one_fetch_and_each_download_attempt():
    """D10 sliding wait: the runner records the phase; a download callback with 0 bytes starts a new
    attempt (a source fallback restarts the clock); clearing another row's fetch leaves the record."""
    clock = iter([1.0, 2.0, 3.0, 4.0])
    progress.begin(PK, CHECKING, clock=lambda: next(clock))
    assert progress.current() == _fp(CHECKING, started=1.0)

    report = progress.downloading(PK, clock=lambda: next(clock))
    report(0, 100)
    report(40, 100)
    assert progress.current() == _fp(DOWNLOADING, done=40, total=100, started=2.0)
    report(0, 200)  # the next source
    assert progress.current() == _fp(DOWNLOADING, done=0, total=200, started=3.0)

    progress.clear(OTHER)
    assert progress.current() is not None
    progress.clear(PK)
    assert progress.current() is None


def test_an_idle_runner_is_woken_once_per_row_per_round(mocker):
    """D10 sliding wait, BS-WK-10: asks for a row wake an idle runner once (only that call reports it);
    a fetching runner is not woken; the start of the next round forgets the wakes, so a row whose claim
    failed is woken for again."""
    runner.reset_for_tests()
    wake = mocker.patch.object(runner, 'wake')
    stop = mocker.Mock(is_set=mocker.Mock(side_effect=[False, True]))
    mocker.patch.object(runner, '_round')
    mocker.patch.object(runner, 'connections')

    woken = [runner.wake_if_idle(PK) for _ in range(3)] + [runner.wake_if_idle(OTHER)]
    progress.begin(OTHER, CHECKING)
    woken.append(runner.wake_if_idle(PK + 10))
    progress.clear(OTHER)
    runner._loop(stop)  # one round, then the stop
    woken.append(runner.wake_if_idle(PK))

    assert woken == [True, False, False, True, False, True]
    assert wake.call_count == 3
    runner.reset_for_tests()
