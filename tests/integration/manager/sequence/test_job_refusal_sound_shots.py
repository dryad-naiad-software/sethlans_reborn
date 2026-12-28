# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a refused sound or shots job goes to another machine, or ends when none can do it (#751, UL-PIC-4).
"""

import pytest

from workers.models import Job, JobFailure, SequenceDiscovery

from ..fits_nowhere_helpers import error_of, go_offline
from ..job_retry_helpers import failure_rows, state
from ..machine_test_helpers import pair_record
from ..unreal_pilot_helpers import claim, fits_record, ready_worker
from .refusal_helpers import NOBODY, REASON, REFUSED, job_of, refuse
from .sequence_helpers import claimed_shots_job, poll_ids, post_shots, shots_job_of, start_discovery
from .sound_helpers import claimed_audio
from .submission_helpers import SUBMISSIONS, small_shots_body
from .system_helpers import beat, report

pytestmark = pytest.mark.django_db


@pytest.fixture
def sound(admin_client, unreal, worker_with_token):
    """``(submission, claimed sound job)``."""
    worker, client = worker_with_token
    submission, job = claimed_audio(admin_client, unreal, worker, client)
    Job.objects.filter(sequence_submission=submission).exclude(pk=job.pk).update(status='DONE')
    return submission, job


@pytest.fixture
def shots(admin_client, unreal, worker_with_token):
    """``(discovery, claimed shots job)``."""
    return claimed_shots_job(admin_client, unreal, *worker_with_token)


class TestSound:

    def test_another_machine_takes_it(self, admin_client, sound, worker_with_token, refusal_other):
        """#751, UL-PIC-4: no try counted; the machine that refused is out; the note gives the reason, no name."""
        (submission, job), (worker, client) = sound, worker_with_token
        go_offline(refusal_other[0])
        fits_record(job.asset, submission.piece_target_sha256, refusal_other[0])
        refuse(client, job)
        assert state(job) == ('QUEUED', None) and failure_rows(job) == [(worker.name, 'refused')]
        data = job_of(admin_client, job)
        assert (data['retry_count'], data['failed_on']) == (0, [worker.name])
        assert data['routing_note'].startswith(f'{REFUSED} ')
        names = [name for each in (worker, refusal_other[0]) for name in (each.name, each.hostname)]
        assert not any(name in data['routing_note'] for name in names)
        assert job.pk not in poll_ids(client) and claim(client, job, worker).status_code == 409
        ready_worker(refusal_other[0])
        assert job_of(admin_client, job)['routing_note'] is None
        assert claim(refusal_other[1], job, refusal_other[0]).status_code == 200

    def test_no_machine_left(self, admin_client, sound, worker_with_token, django_capture_on_commit_callbacks):
        """#751, UL-PIC-4: ERROR with the reason; ``retry-sound/`` starts it again without the mark."""
        (submission, job), (worker, client) = sound, worker_with_token
        refuse(client, job)
        beat(client, worker, django_capture_on_commit_callbacks)
        assert state(job)[0] == 'ERROR' and error_of(job) == NOBODY
        resp = admin_client.post(f'{SUBMISSIONS}{submission.pk}/retry-sound/')
        assert resp.status_code == 200, resp.data
        assert failure_rows(job) == [] and claim(client, job, worker).status_code == 200

    @pytest.mark.parametrize('kind, status', [('machine', 'QUEUED'), ('refused', 'ERROR')], ids=['crashed', 'refused'])
    def test_the_other_machines_memory_test_failed(self, sound, worker_with_token, refusal_other, kind, status,
                                                   django_capture_on_commit_callbacks):
        """#793: an admin can repeat a test that crashed; a refused one stays refused."""
        (submission, job), (worker, client), other = sound, worker_with_token, refusal_other[0]
        record = pair_record(job.asset, submission.piece_target_sha256, other, pilot='ERROR')
        JobFailure.objects.create(job=record.pilot_job, worker=other, worker_name=other.name, kind=kind)
        refuse(client, job)
        beat(client, worker, django_capture_on_commit_callbacks)
        assert state(job)[0] == status


class TestShots:

    def test_another_machine_takes_it(self, admin_client, shots, worker_with_token, refusal_other):
        """#751, UL-PIC-4: the discovery waits, then the other machine reads the shots."""
        (discovery, job), (worker, client) = shots, worker_with_token
        go_offline(refusal_other[0])
        refuse(client, job)
        discovery.refresh_from_db()
        assert (state(job), discovery.status) == (('QUEUED', None), 'QUEUED')
        assert claim(client, job, worker).status_code == 409
        note = job_of(admin_client, job)['routing_note']
        assert note.startswith(f'{REFUSED} ') and worker.name not in note and refusal_other[0].name not in note
        ready_worker(refusal_other[0])
        assert job_of(admin_client, job)['routing_note'] is None
        assert claim(refusal_other[1], job, refusal_other[0]).status_code == 200
        assert post_shots(refusal_other[1], job.pk, small_shots_body()).status_code == 200

    def test_the_note_when_every_machine_refuses_the_project(self, admin_client, unreal, worker_with_token):
        """#751, UL-PIC-4: nobody has claimed it, so no refusal is stored; the note says why it waits."""
        worker, _client = worker_with_token
        ready_worker(worker)
        discovery, _resp = start_discovery(admin_client, unreal)
        job = shots_job_of(discovery)
        assert job_of(admin_client, job)['routing_note'] is None
        report(worker, refused_assets=[unreal.pk])
        assert job_of(admin_client, job)['routing_note'] == (
            "Every online machine that could take it refuses this project until its worker is restarted.")

    def test_no_machine_left(self, admin_client, unreal, shots, worker_with_token, django_capture_on_commit_callbacks):
        """#751, UL-PIC-4: the discovery is settled with the reason and a new one is accepted."""
        (discovery, job), (worker, client) = shots, worker_with_token
        refuse(client, job)
        beat(client, worker, django_capture_on_commit_callbacks)
        assert state(job)[0] == 'ERROR' and error_of(job) == NOBODY
        discovery = SequenceDiscovery.objects.get(pk=discovery.pk)
        assert discovery.status == 'ERROR' and REASON in discovery.error_message
        again, _resp = start_discovery(admin_client, unreal)
        assert again.pk != discovery.pk and claim(client, shots_job_of(again), worker).status_code == 200


def _stored(**fields):
    return lambda worker: type(worker).objects.filter(pk=worker.pk).update(**fields)


@pytest.mark.parametrize('away', [
    go_offline, _stored(hold='paused'), lambda worker: report(worker, reachable=False), _stored(gpu_memory={}),
], ids=['offline', 'on-hold', 'share-unreachable', 'no-card-reading'])
@pytest.mark.parametrize('kind', ['sound', 'shots'])
def test_an_able_machine_that_is_away_keeps_it_waiting(request, kind, away, worker_with_token, refusal_other,
                                                       django_capture_on_commit_callbacks):
    """#751, UL-PIC-4: switched off, held or without its share or card for a moment is not "nobody"."""
    (_, job), (worker, client) = request.getfixturevalue(kind), worker_with_token
    away(refusal_other[0])
    refuse(client, job)
    beat(client, worker, django_capture_on_commit_callbacks)
    assert state(job) == ('QUEUED', None)


@pytest.mark.parametrize('unable', [
    lambda job: {'builds': ('5.7.0-1',)}, lambda job: {'refused_assets': [job.asset_id]},
    lambda job: {'share': r'\\elsewhere.example\other'},
], ids=['another-build', 'project-refused', 'another-share'])
@pytest.mark.parametrize('kind', ['sound', 'shots'])
def test_a_machine_that_can_never_do_it_does_not_keep_it_waiting(request, kind, unable, worker_with_token, refusal_other,
                                                                 django_capture_on_commit_callbacks):
    """#751, UL-PIC-4: what the other machine is set up for, or refuses until its restart, counts at once."""
    (_, job), (worker, client) = request.getfixturevalue(kind), worker_with_token
    report(refusal_other[0], **unable(job))
    refuse(client, job)
    beat(client, worker, django_capture_on_commit_callbacks)
    assert state(job)[0] == 'ERROR' and error_of(job) == NOBODY
