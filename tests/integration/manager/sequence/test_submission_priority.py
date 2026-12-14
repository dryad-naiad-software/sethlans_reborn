# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: priorities of Unreal jobs (PR-2, PR-3, PR-4, PR-6).

A version's pieces and audio jobs copy its priority (PR-3); a pilot and a
shots job are Urgent (PR-4); the priority action of a version sets the
version and every job, DONE ones included, and a pilot or shots job is
refused (PR-6).
"""

import pytest

from workers.models import Job, JobStatus, SequenceSubmission

from ..priority_helpers import JOBS, SUBMISSIONS, priority_url
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import created_job, pilots, ready_worker
from .sequence_helpers import start_discovery
from .submission_helpers import done_discovery, submit
from .sound_helpers import audio_jobs_of

ALWAYS_FIRST = "Memory tests and shot discovery always run first."


@pytest.fixture
def asset(db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    return unreal_asset()


def _version_jobs(submission):
    return Job.objects.filter(sequence_submission=submission)


@pytest.mark.django_db
class TestUrgentJobs:

    def test_pilot_and_shots_job_are_urgent(self, admin_client, asset, worker_with_token):
        """PR-4: the memory test and the shot discovery start at Urgent, whatever the job behind them."""
        ready_worker(worker_with_token[0])
        job = created_job(admin_client, asset, priority=0)
        discovery, _ = start_discovery(admin_client, asset)
        shots = Job.objects.get(pk=discovery.job_id)
        assert (job.priority, pilots(asset)[0].priority, shots.priority) == (0, 3, 3)

    def test_pilot_and_shots_job_are_refused_the_action(self, admin_client, asset, worker_with_token):
        """PR-4, PR-6: an Urgent job that always runs first cannot be changed."""
        ready_worker(worker_with_token[0])
        created_job(admin_client, asset)
        discovery, _ = start_discovery(admin_client, asset)
        for job in (pilots(asset)[0], Job.objects.get(pk=discovery.job_id)):
            resp = admin_client.post(priority_url(JOBS, job.pk), {'priority': 0}, format='json')
            assert (resp.status_code, resp.data['detail']) == (409, ALWAYS_FIRST)
            assert Job.objects.get(pk=job.pk).priority == 3


@pytest.mark.django_db
class TestVersion:

    @pytest.fixture
    def version(self, admin_client, asset, worker_with_token):
        worker, client = worker_with_token
        done_discovery(admin_client, asset, worker, client)
        submission, resp = submit(admin_client, asset, sound=True, priority=2)
        assert resp.data['priority'] == 2
        return submission

    def test_pieces_and_audio_jobs_copy_it(self, version):
        """PR-3: every piece and audio job of a version takes its priority."""
        assert audio_jobs_of(version)
        assert _version_jobs(version).count() > len(audio_jobs_of(version))
        assert set(_version_jobs(version).values_list('priority', flat=True)) == {2}

    def test_version_cascades_done_jobs_included(self, admin_client, version):
        """PR-6: one call sets the version and all its jobs; updated_jobs counts the jobs."""
        total = _version_jobs(version).count()
        done = _version_jobs(version).first()
        Job.objects.filter(pk=done.pk).update(status=JobStatus.DONE)
        resp = admin_client.post(priority_url(SUBMISSIONS, version.pk), {'priority': 0}, format='json')
        assert (resp.status_code, resp.data) == (200, {'priority': 0, 'updated_jobs': total})
        assert set(_version_jobs(version).values_list('priority', flat=True)) == {0}
        assert SequenceSubmission.objects.get(pk=version.pk).priority == 0

    def test_a_piece_is_409_naming_the_version(self, admin_client, version):
        """PR-6: a piece or audio job of a version is refused and left as it was."""
        for job in (_version_jobs(version).filter(unreal_kind='render').first(), audio_jobs_of(version)[0]):
            resp = admin_client.post(priority_url(JOBS, job.pk), {'priority': 3}, format='json')
            assert resp.status_code == 409
            assert resp.data['detail'] == f"This job belongs to version '{version.name}'; set the priority there."
            assert Job.objects.get(pk=job.pk).priority == 2
