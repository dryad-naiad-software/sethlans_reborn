# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#652: an update of an animation or tiled job writes only the sent values, on the locked row.
"""
import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from workers.models import Animation, Job, JobStatus, TiledJob
from workers.views.animations import AnimationViewSet
from workers.views.tiled_jobs import TiledJobViewSet

from .priority_helpers import ANIMATIONS, TILED_JOBS, animation_body, tiled_body

pytestmark = pytest.mark.django_db

#: URL, create body, viewset, model, what a result saves, progress text when every child is DONE.
KINDS = {
    'animation': (ANIMATIONS, animation_body, AnimationViewSet, Animation,
                  {'status': 'DONE', 'total_render_time_seconds': 99, 'thumbnail': 'late.png'},
                  '3 of 3 frames complete'),
    'tiled job': (TILED_JOBS, tiled_body, TiledJobViewSet, TiledJob,
                  {'status': 'DONE', 'total_render_time_seconds': 99, 'output_file': 'late.png',
                   'thumbnail': 'late_thumb.png'},
                  '4 of 4 tiles complete'),
}


def _made(client, kind, project, asset, **extra):
    url, body = KINDS[kind][:2]
    resp = client.post(url, body(project, asset, **extra), format='json')
    assert resp.status_code == 201, resp.data
    return resp.data['id'], f"{url}{resp.data['id']}/"


def _meanwhile(mocker, kind, change):
    """Run ``change()`` after the request has read and validated the row, before it saves."""
    viewset = KINDS[kind][2]
    perform_update = viewset.perform_update

    def changed_first(view, serializer):
        change()
        perform_update(view, serializer)

    mocker.patch.object(viewset, 'perform_update', changed_first)


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_rename_keeps_what_was_saved_meanwhile(admin_client, project, asset, mocker, kind):
    """#652: status, render time and files survive, and the answer shows them and the fresh counts."""
    pk, url = _made(admin_client, kind, project, asset)
    model, saved, progress = KINDS[kind][3:]

    def a_result_arrives():
        Job.objects.update(status=JobStatus.DONE)
        model.objects.filter(pk=pk).update(**saved)

    _meanwhile(mocker, kind, a_result_arrives)
    resp = admin_client.patch(url, {'name': 'Renamed652'}, format='json')
    assert resp.status_code == 200, resp.data
    assert (resp.data['name'], resp.data['status'], resp.data['total_render_time_seconds'], resp.data['progress']) == (
        'Renamed652', 'DONE', 99, progress)
    assert model.objects.filter(pk=pk).values('name', *saved).get() == {'name': 'Renamed652', **saved}


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_rename_locks_the_row_then_writes_only_the_name(admin_client, project, asset, kind):
    """#652: the lock is the first write statement, and no other column is sent."""
    _, url = _made(admin_client, kind, project, asset)
    table = KINDS[kind][3]._meta.db_table
    with CaptureQueriesContext(connection) as queries:
        resp = admin_client.patch(url, {'name': 'Renamed652'}, format='json')
    assert resp.status_code == 200, resp.data
    statements = [query['sql'].replace('`', '"') for query in queries]  # MySQL quotes names with backticks
    writes = [sql.split(' WHERE ')[0] for sql in statements if sql.startswith(f'UPDATE "{table}"')]
    assert [('__write_lock__' in sql, re.findall(r'"(\w+)" = ', sql)) for sql in writes] == [
        (True, ['status']), (False, ['name'])]


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_row_deleted_meanwhile_is_a_404(admin_client, project, asset, mocker, kind):
    """#652: no row is left to lock."""
    pk, url = _made(admin_client, kind, project, asset)
    model = KINDS[kind][3]
    _meanwhile(mocker, kind, lambda: model.objects.filter(pk=pk).delete())
    assert admin_client.patch(url, {'name': 'Renamed652'}, format='json').status_code == 404


@pytest.mark.parametrize('kind', list(KINDS))
def test_a_name_taken_meanwhile_is_a_400(admin_client, project, asset, mocker, kind):
    """#652: the unique check ran before the lock; the database's refusal is the taken-name 400."""
    _, url = _made(admin_client, kind, project, asset)
    other, _ = _made(admin_client, kind, project, asset, name='Other652')
    model = KINDS[kind][3]
    _meanwhile(mocker, kind, lambda: model.objects.filter(pk=other).update(name='Renamed652'))
    resp = admin_client.patch(url, {'name': 'Renamed652'}, format='json')
    assert (resp.status_code, resp.data) == (
        400, {'name': [f'{model._meta.verbose_name} with this name already exists.']})
