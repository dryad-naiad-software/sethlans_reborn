# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for ``estimated_percent`` of jobs and of the held job of a worker's card (#857).
"""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator

from tests.unit.manager.card_report_helpers import KEY_2, card, stored
from workers.models import Job, Worker

from .accounts.helpers import make_project, make_user, sign_in
from .estimate_helpers import add_pieces, animation, done, plain_asset, rendering, tiled_job, waiting

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]

JOBS, HEARTBEAT = '/api/jobs/', '/api/heartbeat/'
POLL = {'status': 'QUEUED', 'assigned_worker__isnull': 'true', 'available_versions': '4.2.19'}


def _percents(client):
    return {row['name']: row['estimated_percent'] for row in client.get(JOBS).data}


def test_only_running_pieces_have_a_percentage(admin_client, asset):
    """#857: half of the usual time is 50 %; finished, waiting and single jobs have none."""
    row = animation(asset, done(1000), rendering(500), *waiting(1))
    add_pieces(asset, [done(1000), rendering(500)])
    finished, running, queued = Job.objects.filter(animation=row).order_by('pk')

    percents = _percents(admin_client)

    assert percents.pop(running.name) == 50
    assert set(percents.values()) == {None}
    assert admin_client.get(f'{JOBS}{running.pk}/').data['estimated_percent'] == 50


def test_no_percentage_before_the_first_finished_piece(admin_client, asset):
    """#857: a finished piece of another render does not help."""
    animation(asset, done(1000), name='OtherAnim')
    animation(asset, rendering(500))
    assert set(_percents(admin_client).values()) == {None}


def test_a_person_sees_it_on_their_own_piece():
    """#857: it names no machine, so the owner may see it."""
    owner = make_user('ann')
    row = animation(plain_asset(make_project(owner)), done(1000), rendering(500))
    assert _percents(sign_in(owner))[row.jobs.get(status='RENDERING').name] == 50


def test_a_worker_never_gets_it(worker_with_token, asset):
    """#857: neither the poll, a worker's read of its job nor its claim carries the field, nor costs its queries."""
    worker, client = worker_with_token
    row = animation(asset, done(1000), rendering(500, assigned_worker=worker), *waiting(1))
    polled = client.get(JOBS, POLL).data
    assert [job['animation'] for job in polled] == [row.pk]
    assert 'estimated_percent' not in polled[0]
    with CaptureQueriesContext(connection) as queries:
        held = client.get(f"{JOBS}{row.jobs.get(status='RENDERING').pk}/")
    assert held.status_code == 200 and 'estimated_percent' not in held.data
    assert not [query for query in queries if 'ROW_NUMBER' in query['sql']]
    claimed = client.post(f"{JOBS}{polled[0]['id']}/claim/", {'worker_id': worker.pk}, format='json')
    assert claimed.status_code == 200 and 'estimated_percent' not in claimed.data


def test_the_schema_lets_a_worker_answer_leave_it_out():
    """#857: the field is documented and not required, as a worker's answer has none."""
    job = SchemaGenerator().get_schema(request=None, public=True)['components']['schemas']['Job']
    assert job['properties']['estimated_percent']['nullable'] is True
    assert 'estimated_percent' not in job['required']


def test_a_list_costs_the_same_for_one_and_twenty(admin_client, asset):
    """#857: one running piece of each kind of render or twenty: the same number of queries."""
    counts = []
    for upto in (1, 20):
        for number in range(1 if upto == 20 else 0, upto):
            animation(asset, done(1000), rendering(500), name=f'Anim{number}')
            tiled_job(asset, done(1000), rendering(500), name=f'Tiles{number}')
        admin_client.get(JOBS)
        with CaptureQueriesContext(connection) as queries:
            values = list(_percents(admin_client).values())
        assert values.count(50) == 2 * upto
        counts.append(len(queries))
    assert counts[0] == counts[1]


def _cards(client, worker):
    row = next(row for row in client.get(HEARTBEAT).data if row['id'] == worker.pk)
    return row['card_status']['cards']


def _report(worker, *cards):
    Worker.objects.filter(pk=worker.pk).update(card_status=stored(cards=list(cards)))


def test_a_card_shows_the_progress_of_the_job_it_holds(admin_client, worker_with_token, make_worker_client, asset):
    """#857: only beside a job that renders on that same worker; every other card is as reported."""
    worker, client = worker_with_token
    other, _client, _token = make_worker_client('other-host')
    row = animation(asset, done(1000), rendering(500, assigned_worker=worker), done(1000, assigned_worker=worker))
    running, finished = row.jobs.get(status='RENDERING'), row.jobs.filter(status='DONE').last()
    held, old = card(job_id=running.pk, renderer='BLENDER'), card(key=KEY_2, job_id=finished.pk, renderer='BLENDER')
    _report(worker, held, old)
    _report(other, held, card(key=KEY_2))

    assert _cards(admin_client, worker) == [{**held, 'estimated_percent': 50}, old]
    assert _cards(admin_client, other) == [held, card(key=KEY_2)]
    answer = client.post(HEARTBEAT, {'hostname': worker.hostname}, format='json')
    assert answer.data['card_status']['cards'] == [held, old]  # the worker's own answer never has it


def test_a_card_holding_a_single_job_has_no_number(admin_client, worker_with_token, asset):
    """#857: a single job is never estimated: null beside it."""
    worker, _client = worker_with_token
    job, = add_pieces(asset, [rendering(500, assigned_worker=worker)])
    _report(worker, card(job_id=job.pk, renderer='BLENDER'))
    assert _cards(admin_client, worker)[0]['estimated_percent'] is None


def test_the_worker_list_costs_the_same_for_one_and_twenty(admin_client, make_worker_client, asset):
    """#857: twenty machines at work cost the queries of one."""
    counts = []
    row = animation(asset, done(1000))
    for upto in (1, 20):
        for number in range(1 if upto == 20 else 0, upto):
            worker, _client, _token = make_worker_client(f'host-{number}')
            job, = add_pieces(asset, [rendering(500, assigned_worker=worker)], animation=row)
            _report(worker, card(job_id=job.pk, renderer='BLENDER'))
        admin_client.get(HEARTBEAT)
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get(HEARTBEAT).data
        assert [item['card_status']['cards'][0]['estimated_percent'] for item in rows] == [50] * upto
        counts.append(len(queries))
    assert counts[0] == counts[1]
