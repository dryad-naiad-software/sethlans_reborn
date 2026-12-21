# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-OW-2, UR-OW-3, UR-OW-4: someone else's object is a missing one, on every person route, body and filter."""
import json
import uuid

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from .route_table import ROUTES
from .scope_helpers import snapshot

pytestmark = pytest.mark.django_db

# The row each route family reads by the pk in its URL.
FAMILY_ROW = {'projects': 'project', 'jobs': 'job', 'animations': 'animation', 'animation-videos': 'video',
              'assets': 'asset', 'tiled-jobs': 'tiled'}
BODIES = {'choose-blend': {'blend_path': 'x.blend'}, 'priority': {'priority': 1}, 'PATCH': {'name': 'Taken over'},
          'PUT': {'name': 'Taken over'}}
PERSON_PK_ROUTES = sorted(
    (route, method) for (route, method), who in ROUTES.items()
    if 'person' in who and '<pk>' in route and route.split('/')[0] in FAMILY_ROW)


@pytest.mark.parametrize('route, method', PERSON_PK_ROUTES, ids=[f'{m}-{r}' for r, m in PERSON_PK_ROUTES])
def test_every_person_route_with_someone_elses_object_is_404_and_changes_nothing(world, route, method):
    """UR-OW-4: Ann calls each route a person may call on Bob's row; it answers 404 and no row changes."""
    row = getattr(world.bob_rows, FAMILY_ROW[route.split('/')[0]])
    body = BODIES.get(route.rstrip('/').rsplit('/', 1)[-1]) or BODIES.get(method) or {}
    before = snapshot()
    call = getattr(world.ann, method.lower())
    response = call('/api/' + route.replace('<pk>', str(row.pk)), **({'data': body, 'format': 'json'} if body else {}))
    assert response.status_code == 404, response.content
    assert snapshot() == before


def _asset_upload(client, project):
    blend = SimpleUploadedFile('scene.blend', b'BLENDER' + b'\x00' * 57, content_type='application/octet-stream')
    return client.post('/api/assets/', {'name': 'NewScene', 'project': str(project), 'blend_file': blend},
                       format='multipart')


def _job(client, asset):
    return client.post('/api/jobs/', {'name': 'NewJob', 'asset_id': asset, 'output_file_pattern': '//o/f_####.png',
                                      'start_frame': 1, 'end_frame': 1}, format='json')


def _animation(client, project, asset):
    return client.post('/api/animations/', {
        'name': 'NewAnimation', 'project': str(project), 'asset_id': asset, 'output_file_pattern': '//o/f_####.png',
        'start_frame': 1, 'end_frame': 2, 'frame_step': 1}, format='json')


def _tiled(client, project, asset):
    return client.post('/api/tiled-jobs/', {
        'name': 'NewTiled', 'project': str(project), 'asset_id': asset, 'final_resolution_x': 640,
        'final_resolution_y': 480, 'tile_count_x': 2, 'tile_count_y': 2}, format='json')


def _video(client, animation):
    return client.post('/api/animation-videos/', {'animation': animation, 'video_settings': {}}, format='json')


# field -> (the kind of row it names, call(client, caller's own rows, the pk to name)); the other keys are the caller's own.
WRITES = {
    'asset.project': ('project', lambda c, own, pk: _asset_upload(c, pk)),
    'job.asset_id': ('asset', lambda c, own, pk: _job(c, pk)),
    'animation.project': ('project', lambda c, own, pk: _animation(c, pk, own.asset.pk)),
    'animation.asset_id': ('asset', lambda c, own, pk: _animation(c, own.project.pk, pk)),
    'tiled.project': ('project', lambda c, own, pk: _tiled(c, pk, own.asset.pk)),
    'tiled.asset_id': ('asset', lambda c, own, pk: _tiled(c, own.project.pk, pk)),
    'video.animation': ('animation', lambda c, own, pk: _video(c, pk)),
}
GONE = {'project': uuid.uuid4, 'asset': lambda: 999_999, 'animation': lambda: 999_999}


def _shape(response, pk):
    """The answer with the looked-up key replaced, so a missing row and a hidden one compare equal."""
    return response.status_code, json.loads(json.dumps(response.json()).replace(str(pk), '<pk>'))


@pytest.mark.parametrize('field', sorted(WRITES))
def test_a_body_naming_someone_elses_row_is_the_answer_for_a_missing_one(world, field):
    """UR-OW-3: every project, asset and animation a body can name is scoped; Bob's row answers as a missing one."""
    kind, call = WRITES[field]
    bobs, gone = getattr(world.bob_rows, kind), GONE[kind]()
    before = snapshot()
    hidden = call(world.ann, world.ann_rows, bobs.pk)
    missing = call(world.ann, world.ann_rows, gone)
    assert hidden.status_code in (400, 404), hidden.content
    assert _shape(hidden, bobs.pk) == _shape(missing, gone)
    assert snapshot() == before


FILTERS = [('jobs', 'asset__project', 'project'), ('jobs', 'animation', 'animation'), ('jobs', 'tiled_job', 'tiled'),
           ('assets', 'project', 'project'), ('animations', 'project', 'project'),
           ('tiled-jobs', 'project', 'project'), ('animation-videos', 'animation', 'animation')]


@pytest.mark.parametrize('url, name, kind', FILTERS, ids=[f'{u}?{n}' for u, n, _ in FILTERS])
def test_a_filter_choice_of_someone_else_is_the_answer_for_a_missing_one(world, url, name, kind):
    """UR-OW-3: every foreign-key filter offers the caller's own rows only."""
    bobs = getattr(world.bob_rows, kind)
    gone = uuid.uuid4() if kind in ('project', 'tiled') else 999_999
    hidden = world.ann.get(f'/api/{url}/', {name: bobs.pk})
    missing = world.ann.get(f'/api/{url}/', {name: gone})
    assert hidden.status_code == 400
    assert _shape(hidden, bobs.pk) == _shape(missing, gone)
    assert world.admin.get(f'/api/{url}/', {name: bobs.pk}).status_code == 200


def test_assigned_worker_is_not_a_filter_of_a_person(world):
    """UR-OW-3: it names machines; a person's list ignores it, an admin's list checks it."""
    assert world.ann.get('/api/jobs/', {'assigned_worker': 999_999}).status_code == 200
    assert world.admin.get('/api/jobs/', {'assigned_worker': 999_999}).status_code == 400


def test_the_api_answers_json_only(world):
    """UR-OW-3: no browsable page, whose filter form lists every project and worker name."""
    browser = {'HTTP_ACCEPT': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8'}
    for client in (world.ann, world.admin):
        response = client.get('/api/jobs/', **browser)
        assert (response.status_code, response['Content-Type']) == (200, 'application/json')
    assert world.ann.get('/api/jobs/', {'format': 'api'}).status_code == 404


def test_the_scope_leaves_workers_and_other_clients_alone(world, worker_with_token):
    """UR-OW-2: a worker still lists and reads every owner's jobs; a client without a sign-in sees none."""
    worker_client = worker_with_token[1]
    assert {row['id'] for row in worker_client.get('/api/jobs/').json()} == {
        world.ann_rows.job.pk, world.bob_rows.job.pk}
    assert worker_client.get(f'/api/jobs/{world.bob_rows.job.pk}/').status_code == 200
    assert APIClient().get('/api/jobs/').status_code in (401, 403)
