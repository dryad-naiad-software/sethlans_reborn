# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A machine's log, asked for by an admin and sent after the machine's own heartbeat (#895)."""

import json
import re
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from django.db import connection, connections
from django.test.utils import CaptureQueriesContext
from django.utils import timezone
from rest_framework.test import APIClient

from shared.log_lines import MAX_JSON_BYTES, MAX_LINES, json_size
from sethlans_manager.body_limits import json_limit_for_path
from workers.models import Worker, WorkerLog
from workers.services import worker_logs, worker_watch

from .accounts.helpers import make_user
from .sqlite_file_db import sqlite_file_database  # noqa: F401 - fixture

pytestmark = pytest.mark.django_db

HEARTBEAT = '/api/heartbeat/'
ANSWER = f'{HEARTBEAT}log/'
LINES_COLUMN = re.compile(r'\blines\b')
LINE = {'at': '2026-06-01T12:00:00Z', 'level': 'INFO', 'text': '[agent] started'}


@pytest.fixture(autouse=True)
def _nothing_noted(monkeypatch):
    monkeypatch.setattr(worker_logs, '_noted', {})


@pytest.fixture
def machine(make_worker_client):
    """A machine whose last heartbeat said it can send its log: ``(worker, client)``."""
    worker, client, _token = make_worker_client('log-machine')
    _beat(worker, client)
    return worker, client


def _beat(worker, client, **fields):
    answer = client.post(HEARTBEAT, {'hostname': worker.hostname, 'can_send_log': True, **fields}, format='json')
    assert answer.status_code == 200, answer.data
    return answer.json()


def _url(worker):
    return f'{HEARTBEAT}{worker.uuid}/log/'


def _ask(admin_client, machine):
    """Ask, and return the request as the machine's next heartbeat brings it."""
    assert admin_client.post(_url(machine[0])).status_code == 202
    return _beat(*machine)['log_request']


def _send(client, request_id, lines=(LINE,), cut=False):
    return client.post(ANSWER, {'id': request_id, 'lines': list(lines), 'cut': cut}, format='json')


def _age(worker, **ages):
    """Move the named times of the row into the past."""
    now = timezone.now()
    WorkerLog.objects.filter(worker=worker).update(**{name: now - age for name, age in ages.items()})


def test_from_the_request_to_the_copy(admin_client, admin_user, machine):
    """#895: asked, carried by every heartbeat answer until the machine answers once, then shown."""
    worker, client = machine
    assert 'log_request' not in _beat(worker, client)
    empty = {'state': 'none', 'requested_at': None, 'received_at': None, 'cut': False, 'lines': []}
    assert admin_client.get(_url(worker)).json() == empty

    asked = admin_client.post(_url(worker))
    assert asked.status_code == 202 and asked.json()['state'] == 'waiting'
    request = _beat(worker, client)['log_request']
    assert request == {'id': str(uuid.UUID(request['id'])), 'user_id': admin_user.pk} == _beat(worker, client)['log_request']
    assert admin_client.get(_url(worker)).json() == {**empty, **asked.json()}

    sent = _send(client, request['id'], cut=True)
    assert sent.status_code == 204 and not sent.content
    shown = admin_client.get(_url(worker))
    assert shown['Cache-Control'] == asked['Cache-Control'] == 'private, no-store'
    assert shown.json() == {'state': 'here', 'requested_at': asked.json()['requested_at'], 'cut': True,
                            'received_at': shown.json()['received_at'], 'lines': [LINE]}
    assert shown.json()['received_at'] is not None and 'log_request' not in _beat(worker, client)


def test_a_second_request_joins_the_open_one(admin_client, machine):
    """#895: one open request for each machine; the first admin's id stays with it."""
    worker, client = machine
    first = _ask(admin_client, machine)
    other = APIClient()
    other.force_login(make_user('second', staff=True))

    joined = other.post(_url(worker))

    assert joined.status_code == 202 and _beat(worker, client)['log_request'] == first


def test_a_new_request_waits_ten_seconds(admin_client, machine):
    """#895: an answered request is not followed by the next one at once."""
    worker, client = machine
    _send(client, _ask(admin_client, machine)['id'])
    _age(worker, requested_at=timedelta(seconds=4))

    refused = admin_client.post(_url(worker))
    assert refused.status_code == 429 and refused.json()['code'] == 'asked_just_now'
    assert refused['Retry-After'] in ('5', '6') and refused['Cache-Control'] == 'private, no-store'

    _age(worker, requested_at=timedelta(seconds=10))
    assert admin_client.post(_url(worker)).status_code == 202
    shown = admin_client.get(_url(worker)).json()
    assert shown['state'] == 'waiting' and shown['lines'] == [LINE]


def test_only_the_open_request_takes_an_answer(admin_client, machine, make_worker_client):
    """#895: an unknown, answered, expired or another machine's id is 409 and changes nothing."""
    worker, client = machine
    _other, other_client, _token = make_worker_client('other-machine')
    first = _ask(admin_client, machine)['id']
    assert [_send(client, str(uuid.uuid4())).status_code, _send(other_client, first).status_code] == [409, 409]
    assert _send(client, first).status_code == 204
    again = _send(client, first, lines=[])
    assert again.status_code == 409 and again.json()['code'] == 'log_request_closed'

    _age(worker, requested_at=timedelta(minutes=1))
    second = _ask(admin_client, machine)['id']
    _age(worker, requested_at=timedelta(minutes=5))

    assert _send(client, second, lines=[]).status_code == 409 and 'log_request' not in _beat(worker, client)
    shown = admin_client.get(_url(worker)).json()
    assert shown['state'] == 'here' and shown['lines'] == [LINE]
    assert admin_client.post(_url(worker)).status_code == 202 and _beat(worker, client)['log_request']['id'] != second


@pytest.mark.parametrize('state', ['offline', 'too_old'])
def test_a_machine_that_cannot_answer(admin_client, machine, state):
    """#895: the page says why, and still gives the last copy."""
    worker, client = machine
    _send(client, _ask(admin_client, machine)['id'])
    _age(worker, requested_at=timedelta(minutes=1))
    if state == 'offline':
        Worker.objects.filter(pk=worker.pk).update(last_seen=timezone.now() - timedelta(minutes=2))
    else:
        assert client.post(HEARTBEAT, {'hostname': worker.hostname}, format='json').status_code == 200

    refused, shown = admin_client.post(_url(worker)), admin_client.get(_url(worker)).json()

    assert refused.status_code == 409 and refused.json()['code'] == state and refused.json()['detail']
    assert shown['state'] == state and shown['lines'] == [LINE]


def test_a_registration_without_the_field_keeps_the_last_answer(machine):
    """#895: a heartbeat decides it; only ``true`` counts."""
    worker, client = machine
    assert client.post(HEARTBEAT, {'hostname': worker.hostname, 'os': 'Linux'}, format='json').status_code == 200
    worker.refresh_from_db()
    assert worker.can_send_log
    _beat(worker, client, can_send_log='yes')
    worker.refresh_from_db()
    assert not worker.can_send_log


def test_the_lines_are_masked_again(admin_client, machine):
    """#895: the manager does not rely on the machine's masking; what grows beyond the limit loses the oldest."""
    worker, client = machine
    secret = {'at': None, 'level': 'ERROR', 'text': 'password=a\n' * 80}
    lines = [LINE, *[secret] * 97]
    assert sum(json_size(line) for line in lines) < MAX_JSON_BYTES

    assert _send(client, _ask(admin_client, machine)['id'], lines=lines).status_code == 204

    shown = admin_client.get(_url(worker)).json()
    assert 'password=a' not in json.dumps(shown) and 'password=[redacted]' in shown['lines'][0]['text']
    assert shown['cut'] and LINE not in shown['lines'] and sum(map(json_size, shown['lines'])) <= MAX_JSON_BYTES


@pytest.mark.parametrize('change', [
    {'id': 5}, {'id': 'x'}, {'id': None}, {'cut': 'true'}, {'lines': None}, {'lines': [LINE] * (MAX_LINES + 1)},
    {'lines': [{**LINE, 'path': 'x'}]},
], ids=['number-id', 'no-uuid', 'null-id', 'text-cut', 'no-lines', 'too-many', 'extra-key'])
def test_a_wrong_answer_is_refused_and_the_request_stays_open(admin_client, machine, change):
    """#895: shape and size are checked before anything is stored."""
    request = _ask(admin_client, machine)

    refused = machine[1].post(ANSWER, {'id': request['id'], 'lines': [LINE], 'cut': False, **change}, format='json')

    assert refused.status_code == 400 and _beat(*machine)['log_request'] == request


def test_a_full_answer_fits_the_body_limit():
    """#895: the limit for the lines leaves room for the rest of the body."""
    assert json_limit_for_path(ANSWER) >= MAX_JSON_BYTES + 1024


def test_only_an_admin_session_reads_or_asks(machine, admin_client):
    """#895: not the machine's own token, not a person, not without a session; an unknown machine is 404."""
    worker, client = machine
    person = APIClient()
    person.force_login(make_user('ann'))
    for caller, status in ((client, 403), (person, 403), (APIClient(), 401)):
        for answer in (caller.get(_url(worker)), caller.post(_url(worker)), caller.get('/api/manager-log/')):
            assert answer.status_code == status and answer['Cache-Control'] == 'private, no-store'
    assert admin_client.post(ANSWER, {}, format='json').status_code == 403
    unknown = f'{HEARTBEAT}{uuid.uuid4()}/log/'
    assert admin_client.get(unknown).status_code == admin_client.post(unknown).status_code == 404


def test_a_copy_goes_after_a_day_or_with_its_machine(admin_client, machine):
    """#895: the watch thread removes it; a request that is open then stays."""
    worker, client = machine
    _send(client, _ask(admin_client, machine)['id'])
    _age(worker, requested_at=timedelta(minutes=1), received_at=timedelta(hours=23, minutes=59))
    request = _ask(admin_client, machine)
    worker_watch.run_once()
    assert admin_client.get(_url(worker)).json()['lines'] == [LINE]

    _age(worker, received_at=timedelta(hours=24, seconds=1))
    worker_watch.run_once()

    shown = admin_client.get(_url(worker)).json()
    assert shown['lines'] == [] and shown['received_at'] is None and shown['state'] == 'waiting'
    assert _beat(worker, client)['log_request'] == request
    assert admin_client.delete(f'{HEARTBEAT}{worker.uuid}/').status_code == 204
    assert not WorkerLog.objects.exists()


@pytest.mark.parametrize('can_send, reads', [(True, 1), (False, 0)], ids=['can-send', 'too-old'])
def test_a_heartbeat_nobody_asked_for_costs_one_small_read(admin_client, machine, can_send, reads):
    """#895: every machine sends one every few seconds; the stored lines are not loaded for it, nor by a request."""
    worker, client = machine
    _send(client, _ask(admin_client, machine)['id'])

    with CaptureQueriesContext(connection) as queries:
        assert 'log_request' not in _beat(worker, client, can_send_log=can_send)

    mine = [query['sql'] for query in queries if 'workers_workerlog' in query['sql']]
    assert len(mine) == reads and all(sql.startswith('SELECT') and not LINES_COLUMN.search(sql) for sql in mine)


def test_asking_and_answering_do_not_load_the_old_lines(admin_client, machine):
    """#895: both hold the lock on the machine's row meanwhile."""
    worker, client = machine
    _send(client, _ask(admin_client, machine)['id'])
    _age(worker, requested_at=timedelta(minutes=1))

    with CaptureQueriesContext(connection) as queries:
        assert _send(client, _ask(admin_client, machine)['id']).status_code == 204

    reads = [query['sql'] for query in queries if query['sql'].startswith('SELECT') and 'workers_workerlog' in query['sql']]
    assert reads and not any(LINES_COLUMN.search(sql) for sql in reads)


def _at_once(*calls):
    """Run the calls on threads that start together, each with its own database connection."""
    barrier = threading.Barrier(len(calls))

    def run(call):
        try:
            barrier.wait(timeout=10)
            return call()
        finally:
            connections.close_all()

    with ThreadPoolExecutor(len(calls)) as pool:
        return [done.result(timeout=60) for done in [pool.submit(run, call) for call in calls]]


@pytest.mark.django_db(transaction=True)
def test_requests_and_an_answer_at_the_same_time(admin_user, make_worker_client, sqlite_file_database):  # noqa: F811
    """#895: two requests at once make one; an answer that meets another request is kept and not asked for again."""
    worker, client, _token = make_worker_client('log-machine')
    _beat(worker, client)

    def ask():
        return worker_logs.ask(worker.pk, admin_user.pk)

    first, second = _at_once(ask, ask)
    assert first == second == WorkerLog.objects.get().requested_at
    request_id = WorkerLog.objects.get().request_id

    def ask_again():
        try:
            return ask()
        except worker_logs.Refusal as refusal:
            return refusal.status_code

    stored, asked = _at_once(lambda: worker_logs.store(worker.pk, request_id, [LINE], False), ask_again)

    assert stored is True and asked in (first, 429)
    copy = WorkerLog.objects.get()
    assert copy.request_id is None and copy.lines == [LINE]
