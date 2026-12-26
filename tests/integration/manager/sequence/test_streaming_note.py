# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a version says once that some of its shots were rendered
with texture streaming on (#732).

The note comes with ``piece-result/``, when the memory result the piece's own
memory report named is a second test that really streamed.  The report is the
worker's, so an id in it that is missing, of a wrong type or not this
machine's result of this piece's key gives no note and never fails the piece.
"""

import re

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from tests.row_lock_sql import captured_sql

from workers.models import Job, SequenceSubmission, UnrealMeasurement

from ..machine_test_helpers import emulated_row_locks, pair_record
from ..memory_report_helpers import accepted, piece_record, report_body, stored_report, warnings_of
from ..streaming_helpers import forced
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import JOBS, claim
from .sound_helpers import claimed_audio, post_sound
from .submission_helpers import claimed_piece, piece_body, pieces_of, post_piece, upload_all

pytestmark = pytest.mark.django_db
NOTE = ("Some shots were rendered with texture streaming on because they did not fit a graphics card otherwise. "
        "The first frame after a cut can look slightly soft.")
_LOCK_OR_WRITE = re.compile(r'(?:^\s*UPDATE|\bFROM) "workers_(\w+)"')


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


@pytest.fixture
def streamed(admin_client, asset, worker_with_token):
    """``(submission, the first piece RENDERING, worker, client, its result)``; the second test fits, streaming on."""
    worker, client = worker_with_token
    submission, piece = claimed_piece(admin_client, asset, worker, client)
    record = forced(piece_record(submission, worker), texture_streaming='fully_load')
    return submission, piece, worker, client, record


def _finish(client, piece):
    upload_all(client, piece)
    resp = post_piece(client, piece, piece_body(piece))
    assert resp.status_code == 200, resp.data
    assert Job.objects.get(pk=piece.pk).status == 'DONE'


def _name_in_report(piece, value):
    """Store an accepted report naming ``value``, whatever it is (the endpoint would refuse most of these)."""
    Job.objects.filter(pk=piece.pk).update(
        unreal_memory_report={'report': {'measurement_id': value}, 'result': 'fits'})


def test_two_pieces_give_one_note_and_the_oldest_warning_gives_way(streamed):
    submission, first, worker, client, record = streamed
    old = [f'earlier warning {n}' for n in range(64)]
    SequenceSubmission.objects.filter(pk=submission.pk).update(warnings=old)
    accepted(client, first, report_body(record))
    assert warnings_of(submission) == old  # only a finished piece says it
    _finish(client, first)
    assert warnings_of(submission) == old[1:] + [NOTE]
    second = pieces_of(submission)[1]
    assert claim(client, second, worker).status_code == 200
    accepted(client, second, report_body(record))
    _finish(client, second)
    assert warnings_of(submission) == old[1:] + [NOTE]


@pytest.mark.parametrize('fields', [
    {'streaming_forced': False}, {'texture_streaming': 'off'}, {'texture_streaming': 'unknown'},
], ids=['first-test', 'off', 'unknown'])
def test_a_result_that_did_not_need_or_get_streaming_gives_no_note(streamed, fields):
    """A preset that streams by itself needed no second test; a second test may not have streamed."""
    submission, piece, _worker, client, record = streamed
    UnrealMeasurement.objects.filter(pk=record.pk).update(**fields)
    accepted(client, piece, report_body(record))
    _finish(client, piece)
    assert warnings_of(submission) == []


def test_no_report_gives_no_note(streamed):
    submission, piece, _worker, client, _record = streamed
    _finish(client, piece)
    assert warnings_of(submission) == []


@pytest.mark.parametrize('stored', [['not', 'a', 'report'], {'report': None}, {'report': {}}],
                         ids=['list', 'null-report', 'no-id'])
def test_a_report_without_an_id_gives_no_note(streamed, stored):
    submission, piece, _worker, client, _record = streamed
    Job.objects.filter(pk=piece.pk).update(unreal_memory_report=stored)
    _finish(client, piece)
    assert warnings_of(submission) == []


@pytest.mark.parametrize('value', [None, True, 'x', [1], 10 ** 30],
                         ids=['null', 'true', 'text', 'list', 'huge'])
def test_an_unusable_id_gives_no_note(streamed, value):
    submission, piece, _worker, client, _record = streamed
    _name_in_report(piece, value)
    _finish(client, piece)
    assert warnings_of(submission) == []


@pytest.mark.parametrize('foreign', ['another-machine', 'another-key', 'deleted'])
def test_a_result_that_is_not_the_piece_s_own_gives_no_note(streamed, asset, make_worker_client, foreign):
    submission, piece, worker, client, record = streamed
    if foreign == 'another-machine':
        worker = make_worker_client('mt-note-other')[0]
    target = 'e3' * 32 if foreign == 'another-key' else submission.piece_target_sha256
    other = forced(pair_record(asset, target, worker, verdict='fits'), texture_streaming='fully_load')
    _name_in_report(piece, other.pk)
    if foreign == 'deleted':
        other.delete()
    _finish(client, piece)
    assert warnings_of(submission) == []


def test_a_failed_piece_gives_no_note(streamed):
    submission, piece, _worker, client, record = streamed
    accepted(client, piece, report_body(record))
    resp = client.patch(f'{JOBS}{piece.pk}/', {'status': 'ERROR', 'error_message': 'boom'}, format='json')
    assert resp.status_code == 200, resp.data
    assert warnings_of(submission) == []


def test_a_sound_job_gives_no_note(admin_client, asset, worker_with_token):
    worker, client = worker_with_token
    submission, job = claimed_audio(admin_client, asset, worker, client)
    record = forced(piece_record(submission, worker), texture_streaming='fully_load')
    accepted(client, job, report_body(record))
    resp = post_sound(client, job)
    assert resp.status_code == 200, resp.data
    assert stored_report(job)['report']['measurement_id'] == record.pk
    assert NOTE not in warnings_of(submission)


def test_the_lock_order_stays_job_version_shot(streamed):
    """The version's row is locked last, the memory result only read, and no shot is written before that lock."""
    submission, piece, _worker, client, record = streamed
    accepted(client, piece, report_body(record))
    upload_all(client, piece)
    with emulated_row_locks(), CaptureQueriesContext(connection) as ctx:
        assert post_piece(client, piece, piece_body(piece)).status_code == 200
    assert warnings_of(submission) == [NOTE]
    sql = captured_sql(ctx)
    locks = [(at, _LOCK_OR_WRITE.search(query).group(1)) for at, query in enumerate(sql) if 'FOR UPDATE' in query]
    tables = [table for _at, table in locks]
    assert tables[0] == 'job' and set(tables[1:]) == {'sequencesubmission'}, tables
    writes = [at for at, query in enumerate(sql) if query.lstrip().startswith('UPDATE "workers_sequenceshot"')]
    assert writes and min(writes) > locks[1][0]
