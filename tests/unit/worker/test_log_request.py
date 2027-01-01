# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#895: an admin's request for this machine's log: when it is answered, with what, and what it adds to the log."""
import logging
import threading
import types
import uuid
from collections import deque

import pytest

from sethlans_worker_agent import agent_shutdown, api_log, config, log_request

LINE = '[2026-01-31 12:00:00] [INFO] [worker] '


@pytest.fixture
def machine(monkeypatch, tmp_path, caplog):
    """The log folder, what was posted, and the threads that were started: a test runs them itself."""
    this = types.SimpleNamespace(now=0.0, folder=tmp_path, posted=[], threads=[], outcome=api_log.LogOutcome(api_log.SENT))

    class _Thread:
        def __init__(self, target, args, name, daemon):
            assert daemon  # the stop of the worker never waits for it
            self.run = lambda: target(*args)

        def start(self):
            this.threads.append(self)

    def post(body, stop):
        this.noted_before = [record.getMessage() for record in caplog.records]
        this.posted.append(body)
        return this.outcome

    monkeypatch.setattr(log_request, 'threading', types.SimpleNamespace(Thread=_Thread, Event=threading.Event))
    monkeypatch.setattr(log_request, '_answered', deque(maxlen=32))
    monkeypatch.setattr(log_request, '_busy', {})
    monkeypatch.setattr(log_request, '_noted', {})
    monkeypatch.setattr(log_request, '_clock', lambda: this.now)
    monkeypatch.setattr(agent_shutdown, '_shutdown_event', threading.Event())
    monkeypatch.setattr(config, 'WORKER_LOG_DIR', tmp_path)
    monkeypatch.setattr(api_log, 'post_log', post)
    (tmp_path / 'worker.log').write_text(f'{LINE}started\n', encoding='utf-8')
    return this


def _asked(**changes):
    return {'log_request': {'id': str(uuid.uuid4()), 'user_id': 7, **changes}}


@pytest.mark.parametrize('allowed', [True, False])
def test_every_heartbeat_says_whether_the_log_may_be_sent(monkeypatch, allowed):
    """#895: ``can_send_log`` is the result of the one permission function."""
    monkeypatch.setattr(log_request, 'may_send_log', lambda: allowed)
    payload = {}
    log_request.add_to(payload)
    assert payload == {'can_send_log': allowed}


def test_the_newest_lines_of_the_own_log_are_sent_masked(machine):
    """#895: ``worker.log.1`` and ``worker.log`` only; a file named in the request is not looked at."""
    for name, text in (('worker.log.1', 'older'), ('worker.log.2', 'too old'), ('manager.log', 'another log'),
                       ('worker.log', 'password=hunter2')):
        (machine.folder / name).write_text(f'{LINE}{text}\n', encoding='utf-8')
    answer = _asked(path='manager.log', file='manager.log')
    log_request.handle_answer(answer)
    machine.threads[0].run()
    (body,) = machine.posted
    assert body['id'] == answer['log_request']['id'] and body['cut'] is False
    assert [line['text'] for line in body['lines']] == ['[worker] older', '[worker] password=[redacted]']


def test_the_heartbeat_does_not_wait_and_an_id_is_answered_once(machine):
    """#895: reading and sending happen on the thread; the manager repeats the request on every heartbeat."""
    answer = _asked()
    log_request.handle_answer(answer)
    assert machine.posted == []
    machine.threads[0].run()
    log_request.handle_answer(answer)
    assert len(machine.threads) == len(machine.posted) == 1


def test_a_request_that_comes_while_one_is_answered_is_taken_on_a_later_heartbeat(machine):
    """#895: one thread at a time, and the second request is not lost."""
    log_request.handle_answer(_asked())
    later = _asked()
    log_request.handle_answer(later)
    assert len(machine.threads) == 1
    machine.threads[0].run()
    log_request.handle_answer(later)
    machine.threads[1].run()
    assert machine.posted[1]['id'] == later['log_request']['id']


def test_a_sending_that_hangs_blocks_no_other_after_two_minutes_and_three_may_run(machine):
    """#895: a manager that never ends its answer costs at most three threads, not every later request."""
    for machine.now, running in ((0.0, 1), (119.0, 1), (120.0, 2), (240.0, 3), (360.0, 3)):
        log_request.handle_answer(_asked())
        assert len(machine.threads) == running
    machine.threads[0].run()  # one of them ends after all: there is room again
    log_request.handle_answer(_asked())
    assert len(machine.threads) == 4


def test_a_sending_that_ends_late_does_not_free_a_newer_one(machine):
    """#895: the newer one still runs, so a further request waits for it."""
    log_request.handle_answer(_asked())
    machine.now = 120.0
    log_request.handle_answer(_asked())
    machine.threads[0].run()
    log_request.handle_answer(_asked())
    assert len(machine.threads) == 2
    machine.threads[1].run()
    log_request.handle_answer(_asked())
    assert len(machine.threads) == 3


@pytest.mark.parametrize('answer', [
    None, {'id': 3}, {'log_request': 'x'}, _asked(id='../worker.log'), _asked(id=[1]), _asked(user_id='7'),
    _asked(user_id=True)], ids=['none', 'no-request', 'no-object', 'no-uuid', 'list-id', 'text-user', 'bool-user'])
def test_an_answer_without_a_proper_request_is_left_alone(machine, answer):
    """#895: a worker reads the answer of every heartbeat; a wrong shape neither raises nor sends."""
    log_request.handle_answer(answer)
    assert machine.threads == []


def test_nothing_is_sent_without_permission_or_while_the_worker_stops(machine, monkeypatch):
    """#895: the permission holds whatever the manager asks, and the stop of the worker begins no new work."""
    with monkeypatch.context() as patch:
        patch.setattr(log_request, 'may_send_log', lambda: False)
        log_request.handle_answer(_asked())
    agent_shutdown._shutdown_event.set()
    log_request.handle_answer(_asked())
    assert machine.threads == []


@pytest.mark.parametrize('outcome, warnings', [
    (api_log.LogOutcome(api_log.SENT), []),
    (api_log.LogOutcome(api_log.REFUSED, 'HTTP 409'), [logging.WARNING]),
    (api_log.LogOutcome(api_log.UNSENT, 'ConnectionError'), [logging.WARNING])], ids=['sent', 'refused', 'unsent'])
def test_the_reading_is_noted_before_it_is_sent_and_a_failure_adds_one_warning(machine, caplog, outcome, warnings):
    """#895: the note names the user and is there even when the sending never ends."""
    machine.outcome = outcome
    with caplog.at_level(logging.DEBUG):
        log_request.handle_answer(_asked(user_id=41))
        machine.threads[0].run()
    assert machine.noted_before == ["This machine's log was read for user 41, to be sent to the manager."]
    assert [record.levelno for record in caplog.records] == [logging.INFO, *warnings]
    last = caplog.records[-1].getMessage()
    assert 'user 41' in last and outcome.detail in last


def _read(machine, user_id):
    log_request.handle_answer(_asked(user_id=user_id))
    machine.threads[-1].run()


def test_an_open_page_adds_one_line_per_ten_minutes_and_user(machine, caplog):
    """#895: read every 10 s for 20 minutes by one user and once by another; no reading is left out of the counts."""
    caplog.set_level(logging.INFO)
    for second in range(0, 1200, 10):
        machine.now = float(second)
        _read(machine, 7)
    _read(machine, 8)
    machine.now = 1200.0
    log_request.handle_answer({})  # the page is closed: the last count comes with the next heartbeat
    lines = [record.getMessage() for record in caplog.records]
    assert ['user 7' in line for line in lines] == [True, True, False, True]
    assert 1 + sum(int(line.rstrip('.').rsplit(' ', 1)[1]) for line in (lines[1], lines[3])) == 120


def test_a_reading_after_a_quiet_time_is_logged_at_once_again(machine, caplog):
    """#895: nothing is logged for a time without readings, and the next one is a first one."""
    caplog.set_level(logging.INFO)
    _read(machine, 7)
    for machine.now in (600.0, 1200.0):
        log_request.handle_answer({})
    _read(machine, 7)
    assert [record.getMessage() for record in caplog.records] == [
        "This machine's log was read for user 7, to be sent to the manager."] * 2


def test_a_log_that_cannot_be_read_is_one_line_and_the_next_request_is_answered(machine, monkeypatch, caplog):
    """#895: the line names the kind of error, never the path."""
    with monkeypatch.context() as patch:
        patch.setattr(log_request, 'read_log', lambda path: open(path / 'no-folder'))
        log_request.handle_answer(_asked())
        with caplog.at_level(logging.DEBUG):
            machine.threads[0].run()
    (record,) = caplog.records
    assert 'Error' in record.getMessage() and 'no-folder' not in record.getMessage() and not record.exc_info
    log_request.handle_answer(_asked())
    machine.threads[1].run()
    assert len(machine.posted) == 1


def test_a_thread_that_cannot_start_does_not_fail_the_heartbeat(machine, monkeypatch):
    """#895: a machine out of threads keeps its heartbeat, and answers the next request."""
    def refuse(**_kwargs):
        raise RuntimeError("can't start new thread")
    with monkeypatch.context() as patch:
        patch.setattr(log_request.threading, 'Thread', refuse)
        log_request.handle_answer(_asked())
    log_request.handle_answer(_asked())
    assert len(machine.threads) == 1
