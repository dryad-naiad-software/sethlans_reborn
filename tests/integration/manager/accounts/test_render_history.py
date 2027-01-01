# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``render-history/`` (#885): who sees which tries, the filters, and pages that stay right while renders end."""

import uuid
from datetime import timedelta
from types import SimpleNamespace

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from tests.mysql_self_ref_sql import mysql_compile_connection
from tests.row_lock_sql import captured_sql
from workers.models import Job, Project, RenderRecord
from workers.services import render_history

from ..estimate_helpers import add_pieces, animation, tiled_job, waiting
from ..render_record_helpers import CARD
from .scope_helpers import CARD as SECRET_CARD, NAME

pytestmark = pytest.mark.django_db
URL = '/api/render-history/'
DEVICE = {'kind': 'gpu', 'cards': [{**CARD['cards'][0], 'name': SECRET_CARD}]}


def record(project, minutes=1, job=None, **fields):
    """A try of a frame of ``project`` that ended ``minutes`` ago, after one minute of rendering."""
    ended = fields.pop('ended_at', None) or timezone.now() - timedelta(minutes=minutes)
    fields = {'claim_generation': 1, 'render_name': 'Walk', 'piece_kind': 'frame', 'frame': 12, 'renderer': 'BLENDER',
              'render_engine': 'CYCLES', 'device': DEVICE, 'worker_name': NAME, 'result': 'done', **fields}
    return RenderRecord.objects.create(
        project=project, project_name=project.name, job_id=job.pk if job else 10 ** 9 + RenderRecord.objects.count(),
        started_at=ended - timedelta(minutes=1), ended_at=ended, **fields)


def ended(job, project, minutes=1, **fields):
    """A record of ``job``, which was submitted an hour ago."""
    Job.objects.filter(pk=job.pk).update(submitted_at=timezone.now() - timedelta(hours=1))
    return record(project, minutes, job, **fields)


def ask(client, **query):
    response = client.get(URL, query)
    assert response.status_code == 200, response.content
    return response.json()


def ids(client, **query):
    return [row['id'] for row in ask(client, **query)['results']]


@pytest.fixture
def farm(world):
    """A try of Ann's and an older one of Bob's."""
    return SimpleNamespace(**vars(world), anns=record(world.ann_rows.project), bobs=record(world.bob_rows.project, 5))


def test_who_sees_what(farm):
    """#885: an admin sees every try with machine and card, a user only their own, and neither of the two."""
    assert ids(farm.admin) == [farm.anns.pk, farm.bobs.pk]
    assert (ids(farm.ann), ids(farm.bob)) == ([farm.anns.pk], [farm.bobs.pk])
    [row] = ask(farm.ann)['results']
    assert (row['machine'], row['rendered_on'], row['rendered_on_unknown']) == (None, None, None)
    assert NAME not in str(row) and SECRET_CARD not in str(row)
    row = ask(farm.admin)['results'][0]
    assert (row['machine'], row['rendered_on'], row['project_name']) == (NAME, SECRET_CARD, 'AnnProject')
    Project.objects.filter(pk=farm.ann_rows.project.pk).update(owner=farm.users['bob'])
    assert ids(farm.ann) == [] and len(ids(farm.bob)) == 2  # the tries follow the project


def test_only_an_admin_sees_which_of_two_equal_cards(farm):
    """#893: the address beside the name is part of the card: a user sees nothing of it."""
    twin = {'kind': 'gpu', 'cards': [{**DEVICE['cards'][0], 'twin': True}]}
    RenderRecord.objects.update(device=twin)
    assert ask(farm.admin)['results'][0]['rendered_on'] == f'{SECRET_CARD} (PCI 03:00.0)'
    [row] = ask(farm.ann)['results']
    assert row['rendered_on'] is None and 'PCI' not in str(row) and SECRET_CARD not in str(row)


def test_a_deleted_and_a_renamed_project(farm):
    """#885: the name stays as it was; after a delete only admins see the try, without a link."""
    Project.objects.filter(pk=farm.ann_rows.project.pk).update(name='Renamed')
    assert ask(farm.ann)['results'][0]['project_name'] == 'AnnProject'
    assert ids(farm.ann, search='annproj') == [farm.anns.pk] and ids(farm.ann, search='renamed') == []
    farm.ann_rows.project.delete()
    assert ids(farm.ann) == []
    row = ask(farm.admin)['results'][0]
    assert (row['project'], row['project_name'], row['job'], row['render']) == (None, 'AnnProject', None, None)


def test_a_search_tells_a_user_nothing_about_machines(farm):
    """#885: a hit on a machine's name would name it; admins may search for it."""
    assert ids(farm.ann, search=NAME) == []
    assert ids(farm.admin, search=NAME.lower()) == [farm.anns.pk, farm.bobs.pk]


def test_the_filters(farm, worker_with_token):
    """#885: project, machine, result and period; each alone and together."""
    worker, _client = worker_with_token
    old = record(farm.ann_rows.project, 60 * 24 * 8, result='failed', worker=worker)
    far = {'since': (timezone.now() - timedelta(days=30)).isoformat()}
    assert old.pk not in ids(farm.admin)  # a week when nothing is said
    assert ids(farm.admin, **far) == [farm.anns.pk, farm.bobs.pk, old.pk]
    assert ids(farm.admin, **far, result='failed', machine=worker.uuid, project=farm.ann_rows.project.pk) == [old.pk]
    assert ids(farm.admin, project=farm.bob_rows.project.pk) == [farm.bobs.pk]
    worker.delete()
    assert ask(farm.admin, **far, result='failed')['results'][0]['machine'] == NAME  # the copied name


@pytest.mark.parametrize('query', [
    {'project': 'x\x00'}, {'project': str(uuid.UUID(int=5))}, {'machine': 'x'}, {'machine': str(uuid.UUID(int=5))},
    {'result': 'DONE'}, {'since': 'yesterday'}, {'since': '9999-12-31T23:59:59-14:00'}, {'limit': '0'}, {'limit': '101'},
    {'search': 'a\x00'}, {'search': 'a' * 101}, {'cursor': '1'}, {'cursor': '20260101000000000000-99999999999999999999'},
    {'cursor': '00000101000000000000-1'}, {'cursor': '٢٠٢٦٠١٠١٠٠٠٠٠٠٠٠٠٠٠٠-1'},
], ids=lambda query: next(iter(query)))
def test_a_wrong_value_is_refused(farm, query):
    """#885: always 400, never a database error."""
    response = farm.admin.get(URL, query)
    assert response.status_code == 400 and list(response.json()) == list(query)


@pytest.mark.parametrize('query', [
    {'since': '0001-01-01T00:00:00Z'}, {'since': '9999-01-01T00:00:00Z'}, {'search': "%_\\'\"; --"}, {'search': ''},
    {'cursor': '00010101000000000000-9223372036854775807'},
], ids=['first-year', 'last-year', 'signs', 'no-search', 'first-place'])
def test_an_odd_value_is_no_error(farm, query):
    """#885: the ends of the calendar and the signs of a database pattern."""
    assert ids(farm.admin, **query) == ([farm.anns.pk, farm.bobs.pk] if query in (
        {'since': '0001-01-01T00:00:00Z'}, {'search': ''}) else [])


def test_what_belongs_to_others_does_not_exist(farm, worker_with_token):
    """#885: a user gets the answer for a missing project; the machine filter is refused whoever the machine is."""
    foreign, missing = (farm.ann.get(URL, {'project': pk}) for pk in (farm.bob_rows.project.pk, uuid.UUID(int=5)))
    assert foreign.status_code == missing.status_code == 400
    assert str(farm.bob_rows.project.pk) in foreign.content.decode()
    assert foreign.content.replace(str(farm.bob_rows.project.pk).encode(), b'') == \
        missing.content.replace(str(uuid.UUID(int=5)).encode(), b'')
    real, none = (farm.ann.get(URL, {'machine': pk}) for pk in (worker_with_token[0].uuid, uuid.UUID(int=5)))
    assert (real.status_code, real.content) == (400, none.content)


def test_pages_stay_right_while_renders_end(farm):
    """#885: every try exactly once, also many that ended at the same moment (a cancel), and with new ones on top."""
    RenderRecord.objects.all().delete()
    moment = timezone.now() - timedelta(minutes=9)
    made = [record(farm.ann_rows.project, ended_at=moment).pk for _ in range(7)]
    seen, answer = [], ask(farm.ann, limit=3)
    while True:
        seen += [row['id'] for row in answer['results']]
        record(farm.ann_rows.project, 0)
        if answer['next'] is None:
            break
        answer = ask(farm.ann, limit=3, cursor=answer['next'], since=answer['since'])
    assert seen == made[::-1]


def test_what_the_piece_was_and_where_it_is(world):
    """#885: words for the piece, and the links while the job is there."""
    project, asset = world.ann_rows.project, world.ann_rows.asset
    anim, wall = animation(asset, *waiting()), tiled_job(asset, *waiting())
    frame, tile = anim.jobs.get(), wall.jobs.get()
    shots = {'piece_kind': 'shots', 'frame': None, 'renderer': 'UNREAL'}
    cases = [
        (ended(frame, project, 1), ('Frame 12', 'animation', str(anim.pk), frame.pk)),
        (ended(tile, project, 2, piece_kind='tile', tile_row=1, tile_column=0), ('Tile 1, 0', 'tiled', str(wall.pk), tile.pk)),
        (ended(world.ann_rows.job, project, 3, piece_kind='image'),
         (None, 'single', str(world.ann_rows.job.pk), world.ann_rows.job.pk)),
        (record(project, 4, piece_kind='frame_tile', tile_row=0, tile_column=1),
         ('Frame 12, tile 0, 1', 'animation', None, None)),
        (record(project, 5, first_shot=3, last_shot=5, **shots), ('Shots 3 to 5', 'sequence', None, None)),
        (record(project, 6, first_shot=3, last_shot=3, **shots), ('Shot 3', 'sequence', None, None)),
        (record(project, 7, first_shot=3, last_shot=3, part_of_shot=True, **shots),
         ('Part of shot 3', 'sequence', None, None)),
    ]
    assert [(row['id'], (row['piece'], row['render_kind'], row['render'], row['job']))
            for row in ask(world.ann)['results']] == [(row.pk, said) for row, said in cases]


@pytest.mark.parametrize('wrong', ['project', 'submitted'])
def test_a_job_that_only_got_the_id(world, wrong):
    """#885: SQLite can give the id of a deleted job out again; its picture may be another person's."""
    job = world.ann_rows.job
    Job.objects.filter(pk=job.pk).update(status='DONE', claim_generation=1, thumbnail='thumbnails/a.png')
    kept = ended(job, world.ann_rows.project)
    [row] = ask(world.admin)['results']
    assert row['job'] == job.pk and row['thumbnail'].endswith('/thumbnails/a.png')
    if wrong == 'project':
        Job.objects.filter(pk=job.pk).update(asset=world.bob_rows.asset)
    else:
        Job.objects.filter(pk=job.pk).update(submitted_at=kept.started_at + timedelta(seconds=1))
    [row] = ask(world.admin)['results']
    assert (row['job'], row['render'], row['thumbnail']) == (None, None, None)


def test_the_picture_is_the_one_of_this_try(world):
    """#885: a failed try does not show what a later one rendered, nor a done one what a job renders now."""
    job, project = world.ann_rows.job, world.ann_rows.project
    Job.objects.filter(pk=job.pk).update(status='DONE', claim_generation=2, thumbnail='thumbnails/a.png')
    ended(job, project, 9, result='failed')
    ended(job, project, 1, claim_generation=2)
    assert [bool(row['thumbnail']) for row in ask(world.ann)['results']] == [True, False]


@pytest.mark.parametrize('status, claims, again', [
    ('ERROR', 1, False), ('QUEUED', 1, True), ('ERROR', 2, True), ('DONE', 2, True)])
def test_failed_for_good_or_tried_again(world, status, claims, again):
    """#885: what the job says now, while it is there."""
    job = world.ann_rows.job
    Job.objects.filter(pk=job.pk).update(status=status, claim_generation=claims)
    ended(job, world.ann_rows.project, result='failed')
    assert ask(world.ann)['results'][0]['tried_again'] is again


def test_a_failed_try_of_a_deleted_job(world):
    """#885: then a later record of the same job says it; a record of another project with that id does not."""
    job, project = SimpleNamespace(pk=777), world.ann_rows.project
    record(project, 9, job, result='failed')
    record(world.bob_rows.project, 3, job, claim_generation=5)
    assert [row['tried_again'] for row in ask(world.ann)['results']] == [False]
    record(project, 5, job, claim_generation=2, result='failed')
    record(project, 1, job, claim_generation=3)
    assert [row['tried_again'] for row in ask(world.ann)['results']] == [None, True, True]


def _cost(client, limit):
    with CaptureQueriesContext(connection) as ctx:
        assert len(ids(client, limit=limit)) == limit
    return [sql for sql in captured_sql(ctx) if '"workers_renderrecord"' in sql or '"workers_job"' in sql]


def test_the_cost_of_a_page(world):
    """#885: three reads for 5 as for 50 rows: the page, its jobs, and the later tries of deleted jobs."""
    project = world.ann_rows.project
    jobs = add_pieces(world.ann_rows.asset, waiting(30), animation=world.ann_rows.animation)
    for number, job in enumerate(jobs):
        ended(job, project, 2 * number + 1, result='failed')
        record(project, 2 * number + 2, result='failed')
    for client in (world.ann, world.admin):
        few, many = _cost(client, 5), _cost(client, 50)
        assert len(few) == len(many) == 3


def test_the_page_on_mysql():
    """#885: the LIMIT stays in the outer query; MySQL has none in an ``IN`` subquery."""
    records = render_history.filtered(RenderRecord.objects.all(), timezone.now(), search='a', with_machines=True)
    mysql = mysql_compile_connection()
    sql, _params = records.order_by('-ended_at', '-pk')[:51].query.get_compiler(connection=mysql).as_sql()
    assert sql.count('SELECT') == 1 and sql.endswith('LIMIT 51')
