# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a version that makes the graphics cards of two machines stop answering is held (#785).

When the hold is set, what it holds back, and how an admin lifts it.  Its ``shots`` jobs, its split shots and
its project card are in ``sequence/test_card_hold_versions.py``.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Asset, Job, JobFailure, Worker
from workers.services import card_hold
from workers.services.machine_tests import MAX_OPEN_PILOTS

from .accounts.helpers import make_user, sign_in
from .card_hold_helpers import HUNG, NOTE, card_stops, hold, is_held, ready_machine, release
from .job_retry_helpers import JOBS, blender_job, blender_worker, fail_on, failure_rows, state
from .machine_test_helpers import heartbeat, pair_record, render_job
from .sequence.sequence_helpers import poll_ids
from .unreal_helpers import unreal_asset
from .unreal_pilot_helpers import claim, fits_record, pilots

pytestmark = pytest.mark.django_db


@pytest.fixture
def capture(django_capture_on_commit_callbacks):
    return django_capture_on_commit_callbacks


@pytest.fixture
def farm(make_worker_client):
    """Three machines that are ready for Unreal, each ``(worker, client)``."""
    return [ready_machine(make_worker_client, f'hold-{letter}') for letter in 'abc']


@pytest.fixture
def version(db):
    return unreal_asset()


def _fault(machine, job, kind='card_fault'):
    JobFailure.objects.create(job=job, worker=machine[0], worker_name=machine[0].name, kind=kind, error=HUNG)


class TestWhenItIsHeld:

    def test_two_machines_hold_it(self, farm, version, capture):
        """#785: also with one job each; both tries count and keep the machine away, as every failure does."""
        first, second = render_job(version, 'One'), render_job(version, 'Two')
        card_stops(farm[0], first, capture)
        assert not is_held(version)
        card_stops(farm[1], second, capture)
        assert is_held(version)
        assert failure_rows(first) == [(farm[0][0].name, 'card_fault')] and state(first) == ('QUEUED', None)

    def test_one_machine_never_holds_it(self, farm, version, capture):
        """#785: however often its card stops, one machine may be the bad one."""
        for name in ('One', 'Two', 'Three'):
            card_stops(farm[0], render_job(version, name), capture)
        assert JobFailure.objects.filter(kind='card_fault').count() == 3 and not is_held(version)

    def test_one_machine_enrolled_again_is_not_a_second_one(self, farm, version, capture):
        """#785: a removed machine counts no more."""
        card_stops(farm[0], render_job(version, 'One'), capture)
        Worker.objects.filter(pk=farm[0][0].pk).delete()
        card_stops(farm[1], render_job(version, 'Two'), capture)
        assert not is_held(version)

    def test_other_failures_and_other_versions_do_not_count(self, farm, version, capture):
        """#785"""
        other = unreal_asset(version.project, name='SentAgain')
        _fault(farm[0], render_job(version, 'Crash'), kind='machine')
        _fault(farm[1], render_job(other, 'Other'))
        card_stops(farm[2], render_job(version, 'One'), capture)
        assert not is_held(version) and not is_held(other)

    def test_a_memory_test_and_a_sound_job_count(self, farm, version, capture):
        """#785: Unreal opens the graphics card for both."""
        render = render_job(version)
        record = pair_record(version, render.unreal_target_sha256, farm[0][0], pilot='QUEUED')
        card_stops(farm[0], record.pilot_job, capture)
        assert failure_rows(record.pilot_job) == [(farm[0][0].name, 'card_fault')]
        fits_record(version, render.unreal_target_sha256, farm[1][0])
        assert claim(farm[1][1], render, farm[1][0]).status_code == 200
        Job.objects.filter(pk=render.pk).update(unreal_kind='audio')
        with capture(execute=True):
            farm[1][1].patch(f'{JOBS}{render.pk}/', {'status': 'ERROR', 'error_message': HUNG,
                                                     'failure_kind': 'card_fault'}, format='json')
        assert is_held(version)

    def test_a_blender_job_cannot_report_it(self, make_worker_client, asset, capture):
        """#785: Unreal only; the failure is the machine's."""
        worker, client = blender_worker(make_worker_client, 'hold-blender')
        job = blender_job(asset)
        with capture(execute=True):
            fail_on(worker, client, job, failure_kind='card_fault')
        assert failure_rows(job) == [(worker.name, 'machine')]


class TestWhatWaits:

    def test_nothing_of_it_is_given_out(self, farm, version, admin_client):
        """#785: poll and claim, for a render and a memory test; the reason is on each; another version goes on."""
        worker, client = farm[2]
        waiting, other = render_job(version, 'Waiting'), render_job(unreal_asset(version.project, name='Next'), 'Next')
        for job in (waiting, other):
            fits_record(job.asset, job.unreal_target_sha256, worker)
        pilot = pair_record(version, 'e' * 64, worker, pilot='QUEUED').pilot_job
        assert set(poll_ids(client)) == {waiting.pk, other.pk, pilot.pk}
        hold(version)
        assert poll_ids(client) == [other.pk]
        for job in (waiting, pilot):
            resp = claim(client, job, worker)
            assert (resp.status_code, resp.data['error']) == (409, NOTE)
            assert state(job)[0] == 'QUEUED'
            assert admin_client.get(f'{JOBS}{job.pk}/').data['routing_note'] == NOTE
        assert claim(client, other, worker).status_code == 200

    def test_a_running_job_finishes_and_nothing_is_ended(self, farm, version, capture):
        """#785: a heartbeat's sweeps end no job of a held version either."""
        worker, client = farm[2]
        running, waiting = render_job(version, 'Running'), render_job(version, 'Waiting')
        fits_record(version, running.unreal_target_sha256, worker)
        assert claim(client, running, worker).status_code == 200
        hold(version)
        heartbeat(client, worker, capture)
        assert state(running) == ('RENDERING', worker.pk) and state(waiting)[0] == 'QUEUED'
        resp = client.patch(f'{JOBS}{running.pk}/', {'status': 'DONE', 'render_time_seconds': 3}, format='json')
        assert resp.status_code == 200, resp.data

    def test_no_memory_test_is_made(self, farm, version, capture):
        """#785: until an admin lets it go on."""
        worker, client = farm[0]
        render_job(version)
        hold(version)
        heartbeat(client, worker, capture)
        assert pilots(version) == []
        assert card_hold.lift(version.pk)
        heartbeat(client, worker, capture)
        assert len(pilots(version)) == 1

    def test_its_waiting_memory_tests_do_not_fill_the_machines_limit(self, farm, version, capture):
        """#785: another version is tested although the limit of open tests is reached with held ones."""
        worker, client = farm[0]
        for number in range(MAX_OPEN_PILOTS):
            pair_record(version, f'{number:064x}', worker, pilot='QUEUED')
        other = unreal_asset(version.project, name='SentAgain')
        render_job(other)
        heartbeat(client, worker, capture)
        assert pilots(other) == []
        hold(version)
        heartbeat(client, worker, capture)
        assert len(pilots(other)) == 1

    def test_it_is_not_ahead_of_anybody(self, version, asset):
        """#785: the farm summary counts with the poll's rule; ``shots`` jobs go on."""
        owner = make_user('hold-behind')
        type(asset.project).objects.filter(pk=asset.project_id).update(owner=owner)
        render_job(version)
        render_job(version, 'Shots', unreal_kind='shots')
        blender_job(asset)
        client = sign_in(owner)
        assert client.get('/api/farm-summary/').data['jobs_ahead'] == 2
        hold(version)
        assert client.get('/api/farm-summary/').data['jobs_ahead'] == 1


class TestAnAdminLetsItGoOn:

    def test_the_count_starts_again(self, farm, version, admin_client, capture):
        """#785: the jobs are offered again, and only two new faults hold it a second time."""
        jobs = [render_job(version, f'Job{number}') for number in range(4)]
        for machine, job in zip(farm, jobs[:2]):
            card_stops(machine, job, capture)
        resp = release(admin_client, version)
        assert resp.status_code == 200 and 'until the worker on that machine is restarted' in resp.data['detail']
        assert not is_held(version)
        card_stops(farm[2], jobs[2], capture)
        assert not is_held(version)
        card_stops(farm[0], jobs[3], capture)
        assert is_held(version)

    def test_a_version_that_is_not_held(self, version, admin_client):
        """#785: 409, and the moment from which faults count does not move."""
        assert release(admin_client, version).status_code == 409
        assert Asset.objects.get(pk=version.pk).card_hold_lifted_at is None

    def test_only_an_admin(self, farm, version):
        """#785: the owner of the project cannot, a worker cannot."""
        owner = make_user('hold-owner')
        type(version.project).objects.filter(pk=version.project_id).update(owner=owner)
        hold(version)
        for client in (sign_in(owner), farm[0][1]):
            assert release(client, version).status_code == 403
        assert is_held(version)

    def test_a_rename_meanwhile_does_not_lift_it(self, version, admin_client, monkeypatch):
        """#785: a change of the asset writes only what was sent."""
        from workers.serializers.assets import AssetSerializer
        real = AssetSerializer.update

        def held_first(self, instance, validated_data):
            hold(version)
            return real(self, instance, validated_data)
        monkeypatch.setattr(AssetSerializer, 'update', held_first)
        resp = admin_client.patch(f'/api/assets/{version.pk}/', {'name': 'Renamed'}, format='multipart')
        assert resp.status_code == 200, resp.data
        assert is_held(version) and Asset.objects.get(pk=version.pk).name == 'Renamed'


class TestTheProjectSaysIt:

    def test_the_owner_reads_it_without_a_machine_name(self, farm, version, admin_client, capture):
        """#785: the held versions of a project, newest first, for its page; the project list leaves them out."""
        owner = make_user('hold-reader')
        type(version.project).objects.filter(pk=version.project_id).update(owner=owner)
        for machine, name in zip(farm, ('One', 'Two')):
            card_stops(machine, render_job(version, name), capture)
        newer = unreal_asset(version.project, name='SentAgain')
        Asset.objects.filter(pk=newer.pk).update(card_hold_since=timezone.now() + timedelta(minutes=1))
        unreal_asset(version.project, name='Fine')
        resp = sign_in(owner).get(f'/api/projects/{version.project_id}/')
        holds = resp.data['unreal_measurement']['card_holds']
        assert [(row['asset_id'], row['name'], row['reason']) for row in holds] == [
            (newer.pk, 'SentAgain', NOTE), (version.pk, version.name, NOTE)]
        assert not any(name in str(holds) for worker, _client in farm for name in (worker.name, worker.hostname))
        [row] = admin_client.get('/api/projects/').data
        assert row['unreal_measurement']['card_holds'] is None
