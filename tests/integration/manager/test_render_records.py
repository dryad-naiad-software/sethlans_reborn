# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The render history of Blender jobs (#885): every way out of RENDERING leaves one record of the try, with the
machine, the card and the start the job itself loses.  ``test_render_record_exits.py`` finds the ways in the source.
"""

from unittest import mock

import pytest
from django.db import DatabaseError, connection
from django.test.utils import CaptureQueriesContext

from workers.models import Animation, AnimationFrame, Job, JobFailure, RenderRecord, TiledJob, Worker
from workers.services import render_records
from workers.services.claim_device import rendered_on
from workers.views import stuck_jobs

from .claim_client import CLAIM_META
from .estimate_helpers import add_pieces, animation, tiled_job, waiting
from .job_retry_helpers import blender_job, blender_worker
from .render_record_helpers import CARD, JOBS, results, running, status_of

pytestmark = pytest.mark.django_db


@pytest.fixture
def render(asset):
    """An animation of two frames; the history follows its first."""
    return animation(asset, *waiting(2), name='Walk')


@pytest.fixture
def job(render):
    return render.jobs.order_by('pk').first()


@pytest.fixture
def holder(worker_with_token):
    """The machine that renders, and its client with the claim of ``running``."""
    worker, client = worker_with_token
    client.defaults[CLAIM_META] = '3'
    return worker, client


def _patch(**body):
    return lambda job, worker, client, admin: client.patch(f'{JOBS}{job.pk}/', body, format='json')


def _yield(reason):
    return lambda job, worker, client, admin: client.post(f'{JOBS}{job.pk}/yield-requeue/', {'reason': reason},
                                                          format='json')


def _admin(method, url, **body):
    def _send(job, worker, client, admin):
        path = url.format(job=job.pk, anim=job.animation_id, project=job.asset.project_id, asset=job.asset_id,
                          worker=worker.uuid)
        return getattr(admin, method)(f'/api/{path}', body, format='json')
    return _send


def _silent(tries):
    """The machine falls silent; ``tries`` earlier losses are counted already."""
    def _reap(job, worker, client, admin):
        Job.objects.filter(pk=job.pk).update(auto_requeue_count=tries)
        Worker.objects.filter(pk=worker.pk).update(last_seen='2025-01-01T00:00:00Z')
        stuck_jobs._last_stuck_check = float('-inf')
        assert stuck_jobs.requeue_stuck_jobs() == 1
    return _reap


# way out -> (what happens, the job's status after it, the record's result, its seconds)
WAYS = {
    'done': (_patch(status='DONE', render_time_seconds=41), 'DONE', 'done', 41),
    'failed-for-good': (_patch(status='ERROR', error_message='boom', render_time_seconds=7), 'ERROR', 'failed', 7),
    'yield': (_yield('worker_shutdown'), 'QUEUED', 'handed_back', None),
    'counted-yield': (_yield('scene_changed'), 'QUEUED', 'handed_back', None),
    'machine-lost': (_silent(0), 'QUEUED', 'handed_back', None),
    'machine-lost-too-often': (_silent(99), 'ERROR', 'failed', None),
    'machine-disabled': (_admin('post', 'heartbeat/{worker}/disable/'), 'QUEUED', 'handed_back', None),
    'machine-removed': (_admin('delete', 'heartbeat/{worker}/'), 'QUEUED', 'handed_back', None),
    'cancel-job': (_admin('post', 'jobs/{job}/cancel/'), 'CANCELED', 'canceled', None),
    'admin-patch': (_admin('patch', 'jobs/{job}/', status='CANCELED'), 'CANCELED', 'canceled', None),
    'cancel-render': (_admin('post', 'animations/{anim}/cancel/'), 'CANCELED', 'canceled', None),
    'cancel-project': (_admin('post', 'projects/{project}/cancel_all_jobs/'), 'CANCELED', 'canceled', None),
    'delete-job': (_admin('delete', 'jobs/{job}/'), None, 'canceled', None),
    'delete-render': (_admin('delete', 'animations/{anim}/'), None, 'canceled', None),
    'delete-scene': (_admin('delete', 'assets/{asset}/'), None, 'canceled', None),
}


@pytest.mark.parametrize('way', WAYS)
def test_one_record_of_the_try(way, job, holder, admin_client):
    """#885: exactly one record, also with a waiting frame beside it; copied before the job forgets its machine."""
    act, status, result, seconds = WAYS[way]
    worker, client = holder
    started = running(Job.objects.filter(pk=job.pk), worker)
    pk, name, project = job.pk, worker.name, job.asset.project
    response = act(job, worker, client, admin_client)
    assert response is None or response.status_code < 300, response.data
    assert status_of(job) == status
    assert results() == [(pk, 3, result, name, seconds)]
    record = RenderRecord.objects.get()
    assert (record.started_at, record.device, record.render_name) == (started, CARD, 'Walk')
    assert (record.project_id, record.project_name) == (project.pk, project.name)
    assert record.ended_at > started
    assert rendered_on(record.result, record.started_at, record.renderer, record.render_engine, record.device) == (
        'Radeon RX 7900 XT', None)


def test_a_failure_that_another_machine_tries_again(job, holder, make_worker_client):
    """#885: the job waits again, but this try failed; the next machine's try gets a record of its own."""
    worker, client = holder
    other, _other_client = blender_worker(make_worker_client, 'other')
    running(Job.objects.filter(pk=job.pk), worker)
    assert _patch(status='ERROR', error_message='boom')(job, worker, client, None).status_code == 200
    assert (status_of(job), JobFailure.objects.count()) == ('QUEUED', 1)
    running(Job.objects.filter(pk=job.pk), other, generation=4)
    render_records.record_exits(job.pk, 'done')
    assert results() == [(job.pk, 3, 'failed', worker.name, None), (job.pk, 4, 'done', other.name, None)]


def test_the_same_result_twice(job, holder):
    """#885: the second report is refused as before; a second record of one claim is dropped without an error."""
    worker, client = holder
    running(Job.objects.filter(pk=job.pk), worker)
    assert [_patch(status='DONE')(job, worker, client, None).status_code for _ in range(2)] == [200, 409]
    assert RenderRecord.objects.get().ended_at == Job.objects.get(pk=job.pk).completed_at  # one end for both
    running(Job.objects.filter(pk=job.pk), worker)
    Job.objects.filter(pk=job.pk).update(started_at=RenderRecord.objects.get().started_at)
    render_records.record_exits(job.pk, 'failed')
    assert results() == [(job.pk, 3, 'done', worker.name, None)]


def test_the_id_of_a_deleted_job_given_out_again(job, holder):
    """#885: SQLite can do that after a migration rebuilt the table; the new job's first try is kept too."""
    worker, _client = holder
    pk, asset = job.pk, job.asset
    running(Job.objects.filter(pk=pk), worker, generation=1)
    render_records.record_exits(pk, 'done')
    Job.objects.filter(pk=pk).delete()
    running(Job.objects.filter(pk=blender_job(asset, name='New', pk=pk).pk), worker, generation=1)
    render_records.record_exits(pk, 'failed')
    assert sorted(results()) == [(pk, 1, 'done', worker.name, None), (pk, 1, 'failed', worker.name, None)]


def test_a_record_that_cannot_be_written(job, holder):
    """#885: a finished render is never answered with an error because of its history."""
    worker, client = holder
    running(Job.objects.filter(pk=job.pk), worker)
    with mock.patch.object(RenderRecord.objects, 'bulk_create', side_effect=DatabaseError('no table')), \
            mock.patch.object(render_records.logger, 'exception') as log:
        assert _patch(status='DONE')(job, worker, client, None).status_code == 200
    assert (status_of(job), RenderRecord.objects.count(), log.call_count) == ('DONE', 0, 1)


def test_a_lost_transaction_is_not_hidden(job, holder):
    """#885: after an error that undid the whole transaction (a MySQL deadlock) going on would lose the exit."""
    worker, _client = holder
    running(Job.objects.filter(pk=job.pk), worker)
    lost = mock.Mock(needs_rollback=True)
    with mock.patch.object(render_records, '_write', side_effect=DatabaseError('deadlock')), \
            mock.patch.object(render_records.transaction, 'get_connection', return_value=lost), \
            mock.patch.object(render_records.transaction, 'atomic'):
        render_records.transaction.atomic.return_value.__exit__ = mock.Mock(return_value=False)
        with pytest.raises(DatabaseError):
            render_records.record_exits(job.pk, 'done')


def _piece(record):
    return (record.piece_kind, record.frame, record.tile_row, record.tile_column, record.render_name)


def test_what_the_piece_was(asset, holder):
    """#885: the numbers of a piece are kept as numbers; the page words them."""
    single = blender_job(asset, name='Still', start_frame=5, end_frame=5)
    tiled = tiled_job(asset, *waiting(name='Wall_Tile_1_0'), name='Wall')
    anim = animation(asset, *waiting(start_frame=12, end_frame=12), name='Walk')
    frame = AnimationFrame.objects.create(animation=anim, frame_number=8)
    [tile] = add_pieces(asset, waiting(name='Walk_Frame_8_Tile_0_1', start_frame=8, end_frame=8), animation=anim,
                        animation_frame=frame)
    jobs = [single, tiled.jobs.get(), anim.jobs.exclude(pk=tile.pk).get(), tile]
    running(Job.objects.all(), holder[0])
    render_records.record_exits(Job.objects.all(), 'done')
    kept = {record.job_id: _piece(record) for record in RenderRecord.objects.all()}
    assert [kept[job.pk] for job in jobs] == [
        ('image', 5, None, None, 'Still'), ('tile', jobs[1].start_frame, 1, 0, 'Wall'),
        ('frame', 12, None, None, 'Walk'), ('frame_tile', 8, 0, 1, 'Walk')]


def test_deleting_a_tiled_render(asset, holder, admin_client):
    """#885: the tiles go with it; the running one is recorded, the waiting one is not."""
    tiled = tiled_job(asset, *waiting(2), name='Wall')
    first = tiled.jobs.order_by('pk').first()
    running(Job.objects.filter(pk=first.pk), holder[0])
    assert admin_client.delete(f'/api/tiled-jobs/{tiled.pk}/').status_code == 204
    assert not TiledJob.objects.exists() and not Job.objects.exists()
    assert results() == [(first.pk, 3, 'canceled', holder[0].name, None)]


def _cancel_queries(admin, asset, rows, holder, running_rows):
    render = animation(asset, *waiting(rows), name=f'Bulk{rows}{running_rows}')
    pks = list(render.jobs.order_by('pk').values_list('pk', flat=True)[:running_rows])
    running(Job.objects.filter(pk__in=pks), holder[0])
    with CaptureQueriesContext(connection) as ctx:
        assert admin.post(f'/api/projects/{asset.project_id}/cancel_all_jobs/').status_code == 200
    return [query['sql'] for query in ctx if 'renderrecord' in query['sql']], len(ctx)


def test_cancel_all_stays_bulk(admin_client, asset, holder):
    """#885: no insert for waiting jobs, one insert for all running ones; the number of statements is constant."""
    assert _cancel_queries(admin_client, asset, 20, holder, 0)[0] == []
    few = _cancel_queries(admin_client, asset, 20, holder, 2)
    many = _cancel_queries(admin_client, asset, 20, holder, 15)
    assert len(few[0]) == len(many[0]) == 1 and few[1] == many[1]
    assert RenderRecord.objects.count() == 17 and Animation.objects.count() == 3
