# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: the failure kind an Unreal worker reports with an ERROR (RT-12).

A ``project`` failure of an Unreal piece or sound job is ERROR at once; everything else keeps the retry of RT-3.
"""

from unittest.mock import MagicMock

import pytest

from workers.models import Job
from workers.serializers import JobSerializer
from workers.services import job_retry
from workers.views.jobs import JobViewSet

from .job_retry_helpers import JOBS, blender_job, blender_worker, error_of, failure_rows, patch_error, state
from .machine_test_helpers import render_job
from .sequence.sound_helpers import claimed_audio
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, claimed_pilot, create_job, fits_record, ready_worker

pytestmark = pytest.mark.django_db
NOT_RETRIED = "Failed on {name}: crash (not retried on another machine)."


@pytest.fixture
def unreal(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


@pytest.fixture
def farm(unreal, worker_with_token, make_worker_client):
    """Machine A claims a piece it fits; machine B fits it too, so a retry could go there."""
    a, a_client = worker_with_token
    ready_worker(a)
    b, _b_client, _token = make_worker_client('rt-kind-b')
    ready_worker(b)
    piece = render_job(unreal)
    for each in (a, b):
        fits_record(unreal, piece.unreal_target_sha256, each)
    assert claim(a_client, piece, a).status_code == 200
    return piece, a, a_client


class TestUnrealPiece:
    @pytest.mark.parametrize('sent, requeued', [('project', False), (None, True), ('machine', True), ('bogus', True)],
                             ids=['project', 'no-field', 'machine', 'unknown'])
    def test_only_project_is_error_at_once(self, farm, sent, requeued):
        """RT-3, RT-12: ``project`` is ERROR with the "not retried" text; the rest is re-queued; never a 400."""
        piece, a, a_client = farm
        extra = {} if sent is None else {'failure_kind': sent}
        assert patch_error(a_client, piece, 'crash', **extra).status_code == 200
        assert state(piece)[0] == ('QUEUED' if requeued else 'ERROR')
        assert failure_rows(piece) == [(a.name, 'machine' if requeued else 'project')]
        if not requeued:
            assert error_of(piece) == NOT_RETRIED.format(name=a.name)

    def test_an_unknown_value_logs_a_short_warning(self, monkeypatch):
        """RT-12: ``failure_kind_of`` gives ``project`` only for ``'project'``; the logged value is cut short."""
        logger = MagicMock()
        monkeypatch.setattr(job_retry, 'logger', logger)
        assert job_retry.failure_kind_of('project') == 'project'
        assert [job_retry.failure_kind_of(raw) for raw in (None, 'machine', 7)] == ['machine'] * 3
        assert job_retry.failure_kind_of('x' * 500) == 'machine'
        message = logger.warning.call_args.args[0] % logger.warning.call_args.args[1:]
        assert logger.warning.call_count == 2 and len(message) < 150


class TestOtherJobs:
    def test_audio_follows_the_same_rule(self, admin_client, unreal, worker_with_token, make_worker_client):
        """RT-1, RT-12: the sound job is retried for a machine failure and ERROR at once for a project one."""
        a, a_client = worker_with_token
        submission, audio = claimed_audio(admin_client, unreal, a, a_client)
        b, _b_client, _token = make_worker_client('rt-kind-b')
        ready_worker(b)
        fits_record(unreal, submission.piece_target_sha256, b)
        assert patch_error(a_client, audio, 'crash', failure_kind='machine').status_code == 200
        assert state(audio)[0] == 'QUEUED'
        Job.objects.filter(pk=audio.pk).update(status='RENDERING', assigned_worker=a)
        assert patch_error(a_client, audio, 'crash', failure_kind='project').status_code == 200
        assert state(audio)[0] == 'ERROR'
        assert failure_rows(audio) == [(a.name, 'machine'), (a.name, 'project')]

    def test_a_blender_frame_is_retried_whatever_is_sent(self, make_worker_client, asset):
        """RT-1, RT-12: a Blender ERROR with ``project`` is re-queued and its row records ``machine``."""
        a, a_client = blender_worker(make_worker_client, 'rt-a')
        blender_worker(make_worker_client, 'rt-b')
        job = blender_job(asset)
        assert claim(a_client, job, a).status_code == 200
        assert patch_error(a_client, job, 'crash', failure_kind='project').status_code == 200
        assert state(job)[0] == 'QUEUED'
        assert failure_rows(job) == [(a.name, 'machine')]

    def test_a_pilot_error_is_error_as_today(self, admin_client, unreal, worker_with_token):
        """RT-1, RT-12: a pilot is never retried; its row records ``machine`` and the report stays as sent."""
        a, a_client = worker_with_token
        pilot = claimed_pilot(admin_client, unreal, a, a_client)
        assert patch_error(a_client, pilot, 'crash', failure_kind='project').status_code == 200
        assert state(pilot)[0] == 'ERROR'
        assert error_of(pilot) == 'crash'
        assert failure_rows(pilot) == [(a.name, 'machine')]


class TestTheKeyIsNotAField:
    def test_an_admin_patch_a_create_and_the_schema_ignore_it(self, admin_client, unreal, asset):
        """RT-12: ``failure_kind`` is on no serializer: a create or an admin PATCH with it works."""
        piece = render_job(unreal)
        assert admin_client.patch(f'{JOBS}{piece.pk}/', {'failure_kind': 'project', 'last_output': 'x'},
                                  format='json').status_code == 200
        assert state(piece)[0] == 'QUEUED' and failure_rows(piece) == []
        assert create_job(admin_client, unreal, name='Still02', failure_kind='project').status_code == 201
        body = {'name': 'BlenderNew', 'asset_id': asset.pk, 'output_file_pattern': '//render/f_####.png',
                'failure_kind': 'project'}
        assert admin_client.post(JOBS, body, format='json').status_code == 201
        assert 'failure_kind' not in JobSerializer().fields  # so it is on no schema and no ``Job(...)``
        assert 'failure_kind' in JobViewSet.partial_update.__doc__  # the schema's description names it
