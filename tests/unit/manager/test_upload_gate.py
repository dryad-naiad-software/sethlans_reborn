# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The queue between Waitress's network thread and the gate thread (issue #592), without a thread."""

import pytest

from sethlans_manager import upload_auth
from sethlans_manager.upload_gate import CHECK_SECONDS, UploadGate


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def woken():
    return []


@pytest.fixture
def gate(mocker, woken):
    mocker.patch.object(upload_auth, 'run_lookup', side_effect=lambda lookup: lookup)
    return UploadGate(lambda: woken.append(1), judge=lambda path, headers: (None, headers),
                      clock=_Clock(), max_waiting=2, run_thread=False)


def _begin(gate, answer='looked up'):
    """Queue a check whose lookup returns *answer*."""
    error, check = gate.begin('/api/assets/', answer)
    assert error is None
    return check


def test_answers_come_in_order_and_wake_the_loop(gate, woken):
    """#592: one lookup at a time; the network thread sees the answer after the wake-up."""
    first, second = _begin(gate, 'one'), _begin(gate, 'two')
    assert not gate.settled(first)
    gate.run_next()
    assert (gate.settled(first), first.error, gate.settled(second)) == (True, 'one', False)
    gate.run_next()
    assert (gate.settled(second), second.error, len(woken)) == (True, 'two', 2)


def test_a_full_queue_is_503_at_once(gate):
    """#592: the waiting checks are bounded; a check nobody waits for frees its place."""
    first, _ = _begin(gate), _begin(gate)
    error, check = gate.begin('/api/assets/', 'x')
    assert (error.code, error.extra_headers, check) == (503, [('Retry-After', '1')], None)
    gate.cancel(first)
    _begin(gate)


def test_the_time_limit_answers_503_and_a_late_answer_is_dropped(gate, woken):
    """#592: a request behind a lookup that hangs is answered after the time limit, once."""
    check = _begin(gate)
    gate.clock.now += CHECK_SECONDS - 0.1
    assert not gate.settled(check)
    gate.clock.now += 0.1
    assert gate.settled(check)
    gate.answer(check, None)
    assert (check.error.code, woken) == (503, [])


def test_no_wake_up_after_stop(gate, woken):
    """#592: the trigger may be closed once the gate has stopped; the thread's loop ends."""
    check = _begin(gate)
    gate.stop()
    gate.answer(check, None)
    assert woken == []
    assert gate.run_next() is False
    assert gate.begin('/api/assets/', 'x')[0].code == 503


def test_no_thread_to_start_is_503(gate, mocker):
    """#592: a check that cannot run refuses the upload and leaves no entry behind."""
    mocker.patch('sethlans_manager.upload_gate.threading.Thread.start', side_effect=RuntimeError('no thread'))
    threaded = UploadGate(lambda: None, judge=lambda path, headers: (None, headers), max_waiting=1)
    assert [threaded.begin('/api/assets/', 'x')[0].code for _ in range(2)] == [503, 503]
    assert not threaded._queue
