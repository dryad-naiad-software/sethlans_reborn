# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The graphics card a job was claimed for, from the claim to the pages (#881)."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.unit.manager.card_report_helpers import card, stored
from workers.models import Job

from .accounts.helpers import make_project, make_user, sign_in
from .estimate_helpers import animation, done, plain_asset, waiting
from .test_project_cards import PROJECTS
from .unreal_helpers import SHARE, caps, set_share, unreal_asset
from .unreal_pilot_helpers import live_card, measure_key
from .worker_write_race_helpers import JOBS_URL, create_job, requeue_job

pytestmark = pytest.mark.django_db
A, B = 'pci:0000:01:00.0', 'pci:0000:02:00.0'
DEVICE_FIELDS = ('rendered_on', 'rendered_on_unknown')


def _gpu(*keys):
    return {'kind': 'gpu', 'card_keys': list(keys)}


def _reports(worker, name):
    """``worker`` reported two cards of the same name."""
    worker.card_status = stored(cards=[card(key=key, name=name) for key in (A, B)])
    worker.save(update_fields=['card_status'])


def _claim(client, worker, job_id, **device):
    answer = client.post(f'{JOBS_URL}{job_id}/claim/', {'worker_id': worker.pk, **device}, format='json')
    assert answer.status_code == 200, answer.data
    assert not set(DEVICE_FIELDS) & set(answer.data)  # nothing new for a worker
    return answer


def _said(client, job_id):
    shown = client.get(f'{JOBS_URL}{job_id}/').data
    return tuple(shown[name] for name in DEVICE_FIELDS)


def test_every_claim_replaces_the_device(admin_client, worker_with_token, make_worker_client, asset):
    """#881: a waiting job says nothing; the next machine's card replaces the first one's, also with nothing."""
    first, client = worker_with_token
    second, other_client, _token = make_worker_client('second')
    second.available_tools = first.available_tools
    second.save(update_fields=['available_tools'])
    _reports(first, 'GeForce RTX 5080')
    _reports(second, 'Radeon RX 7900 XT')
    job_id = create_job(admin_client, asset, 'CardJob')
    assert _said(admin_client, job_id) == (None, None)
    _claim(client, first, job_id, device=_gpu(A))
    assert _said(admin_client, job_id) == ('GeForce RTX 5080 (PCI 01:00.0)', None)  # one of two alike (#893)
    requeue_job(job_id)()
    assert _said(admin_client, job_id) == (None, None)
    _claim(other_client, second, job_id, device=_gpu(A, B))
    assert _said(admin_client, job_id) == ('2 x Radeon RX 7900 XT', None)
    for device in ({}, {'device': _gpu(*[A] * 1000)}):  # not sent; not usable
        requeue_job(job_id)()
        _claim(client, first, job_id, **device)
        assert _said(admin_client, job_id) == (None, 'not_recorded')
        assert Job.objects.get(pk=job_id).claim_device is None


def test_a_refused_claim_leaves_the_device(admin_client, worker_with_token, asset):
    """#881: a Blender job is claimed once."""
    worker, client = worker_with_token
    _reports(worker, 'GeForce RTX 5080')
    job_id = create_job(admin_client, asset, 'CardJob')
    _claim(client, worker, job_id, device=_gpu(A))
    before = Job.objects.values().get(pk=job_id)
    again = {'worker_id': worker.pk, 'device': _gpu(B)}
    assert client.post(f'{JOBS_URL}{job_id}/claim/', again, format='json').status_code == 409
    assert Job.objects.values().get(pk=job_id) == before


def test_a_repeated_unreal_claim_names_the_card_held_now(admin_client, worker_with_token):
    """#881: the answer to the first claim was lost and another card is reserved; only the device changes."""
    worker, client = worker_with_token
    job = Job.objects.create(name='CardUnreal', asset=unreal_asset(), output_file_pattern='//r/u.png')
    measure_key(job, worker=worker)
    set_share(SHARE)
    worker.unreal_capabilities = caps()
    worker.save(update_fields=['unreal_capabilities'])
    live_card(worker)
    _claim(client, worker, job.pk, device=_gpu(A))
    before = Job.objects.values().get(pk=job.pk)
    _claim(client, worker, job.pk, device=_gpu(B))
    after = Job.objects.values().get(pk=job.pk)
    assert [row['claim_device']['cards'][0]['key'] for row in (before, after)] == [A, B]
    assert {**before, 'claim_device': None} == {**after, 'claim_device': None}
    assert _said(admin_client, job.pk) == (None, 'not_known')  # B is not in the machine's report


def test_the_pieces_of_a_render(admin_client):
    """#881: for admins only, as in the job itself, with no query more for more pieces."""
    ann = make_user('ann')
    asset = plain_asset(make_project(ann))
    device = {'kind': 'gpu', 'cards': [{'key': A, 'card_kind': None, 'name': 'GeForce RTX 5080'}]}

    def pieces(client, row):
        with CaptureQueriesContext(connection) as queries:
            answer = client.get(f'{PROJECTS}{asset.project_id}/renders/animation/{row.pk}/pieces/')
        return [tuple(piece[name] for name in DEVICE_FIELDS) for piece in answer.data['results']], len(queries)

    few = animation(asset, done(5, claim_device=device), done(5), *waiting(claim_device=device), name='Few')
    many = animation(asset, *[done(5, claim_device=device)] * 20, name='Many')
    shown, cost = pieces(admin_client, few)
    assert shown == [('GeForce RTX 5080', None), (None, 'not_recorded'), (None, None)]
    assert pieces(admin_client, many) == ([('GeForce RTX 5080', None)] * 20, cost)
    owner, first = sign_in(ann), few.jobs.order_by('pk').first().pk
    assert set(pieces(owner, few)[0]) == {(None, None)}
    assert (_said(admin_client, first), _said(owner, first)) == (('GeForce RTX 5080', None), (None, None))
