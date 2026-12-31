# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Integration tests for the project list with its cards (#859): search, filter, order, who sees it and its cost."""

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator

from workers.models import Job, JobStatus, Project

from .accounts.helpers import client_token_client, make_project, make_user, sign_in
from .estimate_helpers import ago, animation, done, plain_asset, rendering, tiled_job, waiting
from .file_answers import close_file_answer
from .test_project_cards import PROJECTS, put, single

pytestmark = [pytest.mark.django_db, pytest.mark.usefixtures('fixed_clock')]

CARD = {'current_render', 'renders_total', 'last_activity'}


def _asset(owner, name):
    return plain_asset(make_project(owner, name))


@pytest.fixture
def farm(admin_user):
    """Four projects, made in this order a day ago; ``Birch`` was touched last, ``cedar`` has no render."""
    alder, birch, cedar, dogwood = (_asset(admin_user, name) for name in ('Alder', 'Birch', 'cedar', 'Dogwood'))
    put(animation(alder, rendering(50), name='Renders'), 'RENDERING', submitted=5000)
    single(dogwood, 'ERROR', submitted=4000, ended=3000)
    single(birch, 'QUEUED', submitted=-500)
    Job.objects.filter(animation__isnull=False).update(submitted_at=ago(5000))
    for number, asset in enumerate((alder, birch, cedar, dogwood)):
        for row in (asset, asset.project):
            type(row).objects.filter(pk=row.pk).update(created_at=ago(86400 - number))
    return alder, birch, cedar, dogwood


def _names(client, query=''):
    response = client.get(f'{PROJECTS}{query}')
    assert response.status_code == 200, response.data
    return [row['name'] for row in response.data]


@pytest.mark.parametrize('query, names', [
    ('', ['Dogwood', 'cedar', 'Birch', 'Alder']),
    ('?ordering=created_at&limit=2', ['Alder', 'Birch']),
    ('?ordering=name', ['Alder', 'Birch', 'cedar', 'Dogwood']),
    ('?ordering=-last_activity&limit=2', ['Birch', 'Alder']),
    ('?ordering=last_activity&limit=1', ['cedar']),
    ('?search=D', ['Dogwood', 'cedar', 'Alder']),
    ('?state=waiting&state=failed', ['Dogwood', 'Birch']),
    ('?state=rendering&search=birch', []),
    ('?state=waiting&state=failed&ordering=name&limit=1', ['Birch']),
    ('?search=&ordering=&limit=', ['Dogwood', 'cedar', 'Birch', 'Alder']),
])
def test_search_filter_order_and_limit(admin_client, farm, query, names):
    """#859: the plain list keeps its order; everything can be combined, the limit last."""
    assert _names(admin_client, query) == names


@pytest.mark.parametrize('query, field', [
    ('?state=busy', 'state'), ('?ordering=owner', 'ordering'), ('?limit=0', 'limit'),
    ('?limit=1000000000000000000000', 'limit'), ('?search=%00', 'search'),
])
def test_a_wrong_query_is_refused(admin_client, query, field):
    """#859: 400 under the name of the parameter, never a silent full list."""
    response = admin_client.get(f'{PROJECTS}{query}')
    assert response.status_code == 400 and list(response.data) == [field]


def test_a_person_sees_only_their_own_projects():
    """#859: another person's project is neither listed nor counted, whatever the query says."""
    ann, bob = make_user('ann'), make_user('bob')
    for owner, name in ((ann, 'AnnProject'), (bob, 'BobProject')):
        put(animation(_asset(owner, name), rendering(5)), 'RENDERING')
    client = sign_in(ann)
    for query in ('', '?ordering=-last_activity', '?state=rendering', '?search=project'):
        assert _names(client, query) == ['AnnProject']
    other = Project.objects.get(owner=bob)
    assert client.get(f'{PROJECTS}{other.pk}/').status_code == 404


def test_the_picture_is_behind_the_media_check(settings, tmp_path):
    """#859: the address in the card opens for the owner and for nobody else."""
    settings.MEDIA_ROOT = str(tmp_path)
    ann = make_user('ann')
    asset = _asset(ann, 'AnnProject')
    name = f'assets/{asset.project_id}/thumbnails/a.png'
    (tmp_path / name).parent.mkdir(parents=True)
    (tmp_path / name).write_bytes(b'picture')
    single(asset, 'DONE', ended=5, thumbnail=name)
    client = sign_in(ann)
    address = client.get(PROJECTS).data[0]['current_render']['thumbnail']
    assert address == f'http://testserver/media/{name}'
    answer = client.get(address)
    assert answer.status_code == 200
    close_file_answer(answer)
    assert sign_in(make_user('bob')).get(address).status_code == 404


def test_a_connected_computer_gets_the_old_answer(django_assert_max_num_queries):
    """#859: no card for an add-on's token, nothing read for it, and the new parameters do nothing."""
    ann = make_user('ann')
    put(animation(_asset(ann, 'AnnProject'), rendering(5)), 'RENDERING')
    client = client_token_client(ann, 'blender')
    client.get(PROJECTS)
    with django_assert_max_num_queries(4):
        plain = client.get(PROJECTS).data
    assert len(plain) == 1 and not CARD & set(plain[0])
    assert client.get(f'{PROJECTS}?state=done&limit=0').data == plain
    made = client.post(PROJECTS, {'name': 'FromBlender'}, format='json')
    assert made.status_code == 201 and not CARD & set(made.data)
    assert CARD <= set(sign_in(ann).get(PROJECTS).data[0])


@pytest.mark.parametrize('query', ['', '?ordering=-last_activity', '?state=rendering&limit=30'])
def test_the_list_costs_the_same_for_one_and_thirty(admin_client, admin_user, query):
    """#859: one project or thirty, the same number of queries, and none of them writes."""
    counts = []
    for upto in (1, 30):
        for number in range(1 if upto == 30 else 0, upto):
            asset = _asset(admin_user, f'Project{number}')
            put(animation(asset, done(100), rendering(0), *waiting(3)), 'RENDERING', submitted=5)
            tiled_job(asset, *waiting(4))
            single(asset, JobStatus.DONE, ended=100, thumbnail='single.png')
        admin_client.get(f'{PROJECTS}{query}')
        with CaptureQueriesContext(connection) as queries:
            rows = admin_client.get(f'{PROJECTS}{query}').data
        assert [row['current_render']['estimated_seconds_left'] for row in rows] == [420] * upto
        assert all(row['current_render']['thumbnail'] and row['renders_total'] == 3 for row in rows)
        assert not [query for query in queries if query['sql'].startswith(('INSERT', 'UPDATE', 'DELETE'))]
        counts.append(len(queries))
    assert counts[0] == counts[1]


def test_the_schema_describes_the_card():
    """#859: every field is described, the values are named, and the card may be missing."""
    schema = SchemaGenerator().get_schema(request=None, public=True)
    parts = schema['components']['schemas']
    fields = parts['CurrentRender']['properties']
    assert all(field.get('description') for field in fields.values())
    assert parts['ProjectRenderStateEnum']['enum'] == [
        'rendering', 'waiting', 'paused', 'assembling', 'failed', 'canceled', 'done']
    assert not CARD & set(parts['ProjectDetail'].get('required', []))
    query = {item['name']: item for item in schema['paths']['/api/projects/']['get']['parameters']}
    assert set(query) == {'state', 'search', 'ordering', 'limit'} and query['state']['schema']['type'] == 'array'
