# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker management: the watch's tick (WM-AL-2), the disabled-worker safety net
(WM-ADM-3 step 3) and the stale-pending clean-up (WM-ENR-4).  Every test
drives ``run_once`` with an explicit ``now``; nothing sleeps.
"""

from datetime import timedelta

import pytest
from django.contrib.auth import get_user_model
from django.db import OperationalError
from django.utils import timezone

from workers.constants import WORKER_STALENESS_SECONDS
from workers.models import Job, JobStatus, Notification, Worker
from workers.services import worker_watch, worker_watch_state
from workers.views import stuck_jobs

pytestmark = pytest.mark.django_db
User = get_user_model()
STALE = timedelta(seconds=WORKER_STALENESS_SECONDS + 60)


@pytest.fixture(autouse=True)
def _watch_state(monkeypatch):
    worker_watch.reset_for_tests()
    monkeypatch.setattr(stuck_jobs, '_last_stuck_check', 0.0)
    yield
    worker_watch.reset_for_tests()


def _age(worker, delta, **fields):
    """Set ``last_seen`` back by ``delta`` (``auto_now`` needs ``update``) and the other fields."""
    Worker.objects.filter(pk=worker.pk).update(last_seen=timezone.now() - delta, **fields)
    worker.refresh_from_db()
    return worker


def _job(asset, worker, **fields):
    return Job.objects.create(
        name=f'WatchJob{Job.objects.count()}', asset=asset, output_file_pattern='//render/#.png', status=JobStatus.RENDERING,
        assigned_worker=worker, started_at=timezone.now() - timedelta(minutes=10), **fields,
    )


def _watch_running_since(delta):
    worker_watch_state.mark_started(timezone.now() - delta)


class TestRestartGrace:
    """WM-AL-2: a manager restart marks nobody offline and requeues nothing."""

    def test_nobody_is_marked_offline_inside_the_grace(self, make_worker_client, asset):
        worker, _client, _token = make_worker_client('grace')
        _age(worker, STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(seconds=10))

        worker_watch.run_once()

        worker.refresh_from_db()
        job.refresh_from_db()
        assert worker.offline_since is None
        assert job.status == JobStatus.RENDERING
        assert not Notification.objects.exists()

    def test_the_stuck_job_reaper_waits_for_the_grace_too(self, make_worker_client, asset):
        worker, _client, _token = make_worker_client('grace-reaper')
        _age(worker, STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(seconds=10))
        assert stuck_jobs.requeue_stuck_jobs() == 0

        _watch_running_since(STALE)
        stuck_jobs._last_stuck_check = 0.0
        assert stuck_jobs.requeue_stuck_jobs() == 1
        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED


class TestOfflineAlert:
    """WM-AL-2: one alert per transition, then the counted take-back of the worker's jobs."""

    def test_a_stale_eligible_worker_goes_offline_with_one_alert_and_a_counted_requeue(
        self, make_worker_client, asset,
    ):
        worker, _client, _token = make_worker_client('went-dark')
        _age(worker, STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()
        worker_watch.run_once()  # the second tick finds it already offline

        worker.refresh_from_db()
        job.refresh_from_db()
        assert worker.offline_since is not None
        alert = Notification.objects.get()
        assert (alert.kind, alert.worker_name, alert.worker_id) == ('worker_offline', worker.name, worker.pk)
        assert alert.message == f'{worker.name} has gone offline'
        assert alert.link == f'/workers/{worker.uuid}'
        assert job.status == JobStatus.QUEUED
        assert job.assigned_worker_id is None
        assert job.auto_requeue_count == 1

    def test_a_fresh_worker_is_left_alone(self, make_worker_client, asset):
        worker, _client, _token = make_worker_client('alive')
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()

        worker.refresh_from_db()
        job.refresh_from_db()
        assert worker.offline_since is None
        assert job.status == JobStatus.RENDERING
        assert not Notification.objects.exists()

    def test_a_heartbeat_between_the_listing_and_the_update_wins(self, make_worker_client):
        """The conditional update re-checks ``last_seen``: a worker that just reported is not marked."""
        worker, _client, _token = make_worker_client('racing')
        now = timezone.now()
        assert worker_watch._mark_offline(worker.pk, now, now - timedelta(seconds=WORKER_STALENESS_SECONDS)) is False
        assert not Notification.objects.exists()

    def test_a_worker_already_offline_still_holding_a_job_has_it_taken_back_on_the_next_tick(
        self, make_worker_client, asset,
    ):
        """WM-AL-2: the take-back is keyed on staleness, not on the offline transition."""
        worker, _client, _token = make_worker_client('already-off')
        _age(worker, STALE, offline_since=timezone.now() - STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()

        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED
        assert job.auto_requeue_count == 1
        assert not Notification.objects.exists()  # no new transition, no new alert

    def test_offline_since_with_a_fresh_last_seen_leaves_the_job_alone(self, make_worker_client, asset):
        worker, _client, _token = make_worker_client('came-back')
        Worker.objects.filter(pk=worker.pk).update(offline_since=timezone.now() - STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()

        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING

    def test_a_failed_take_back_is_retried_on_the_next_tick(self, make_worker_client, asset, monkeypatch):
        worker, _client, _token = make_worker_client('retry')
        _age(worker, STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))
        real = stuck_jobs._reap_one
        monkeypatch.setattr(stuck_jobs, '_reap_one', lambda *a: (_ for _ in ()).throw(OperationalError('locked')))

        worker_watch.run_once()
        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING

        monkeypatch.setattr(stuck_jobs, '_reap_one', real)
        worker_watch.run_once()
        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED

    def test_a_stop_event_ends_the_pass_between_workers(self, make_worker_client):
        import threading
        worker, _client, _token = make_worker_client('stopping')
        _age(worker, STALE)
        _watch_running_since(timedelta(hours=1))
        stopped = threading.Event()
        stopped.set()
        worker_watch.run_once(stop=stopped)
        worker.refresh_from_db()
        assert worker.offline_since is None

    @pytest.mark.parametrize('state', [{'approval': 'pending'}, {'disabled_at': timezone.now()}], ids=['pending', 'disabled'])
    def test_pending_and_disabled_workers_raise_nothing(self, make_worker_client, state):
        worker, _client, _token = make_worker_client('quiet')
        _age(worker, STALE, **state)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()

        worker.refresh_from_db()
        assert worker.offline_since is None
        assert not Notification.objects.exists()

    def test_one_failing_worker_does_not_stop_the_rest(self, make_worker_client, monkeypatch):
        first, _c1, _t1 = make_worker_client('first')
        second, _c2, _t2 = make_worker_client('second')
        _age(first, STALE)
        _age(second, STALE)
        _watch_running_since(timedelta(hours=1))
        real = worker_watch._mark_offline

        def flaky(pk, now, threshold):
            if pk == first.pk:
                raise RuntimeError('boom')
            return real(pk, now, threshold)
        monkeypatch.setattr(worker_watch, '_mark_offline', flaky)

        worker_watch.run_once()

        second.refresh_from_db()
        assert second.offline_since is not None


class TestDisabledSafetyNet:
    """WM-ADM-3 step 3: jobs a cut-short Disable left RENDERING go back, uncounted."""

    def test_every_rendering_job_of_a_disabled_worker_is_taken_back_uncounted(self, make_worker_client, asset):
        """Once Disable committed no claim can succeed, so even a job started after ``disabled_at`` is a leftover."""
        worker, _client, _token = make_worker_client('left-over')
        disabled_at = timezone.now()
        Worker.objects.filter(pk=worker.pk).update(disabled_at=disabled_at)
        before = _job(asset, worker)
        after = _job(asset, worker)
        Job.objects.filter(pk=after.pk).update(started_at=disabled_at + timedelta(seconds=5))

        worker_watch.run_once()

        for job in (before, after):
            job.refresh_from_db()
            assert job.status == JobStatus.QUEUED
            assert job.auto_requeue_count == 0
            assert job.error_message == "Taken back: the machine was turned off for Sethlans."

    def test_a_stale_disabled_workers_leftover_is_taken_back_uncounted_before_the_offline_sweep(
        self, make_worker_client, asset,
    ):
        """The safety net runs first, so the stuck-job reaper never counts a disabled worker's job."""
        worker, _client, _token = make_worker_client('stale-disabled')
        _age(worker, STALE, disabled_at=timezone.now() - STALE)
        job = _job(asset, worker)
        _watch_running_since(timedelta(hours=1))

        worker_watch.run_once()

        job.refresh_from_db()
        assert job.status == JobStatus.QUEUED
        assert job.auto_requeue_count == 0

    def test_a_worker_enabled_in_between_keeps_its_job(self, make_worker_client, asset):
        """The Job-locked re-check reads the worker again: an Enable after the listing wins."""
        from workers.services import worker_watch_cleanup
        worker, _client, _token = make_worker_client('enabled-between')
        job = _job(asset, worker)
        assert worker_watch_cleanup._take_back_disabled_job(job.pk, worker.pk, 'x') is False
        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING

    def test_an_enabled_worker_keeps_its_jobs(self, make_worker_client, asset):
        worker, _client, _token = make_worker_client('enabled')
        job = _job(asset, worker)
        worker_watch.run_once()
        job.refresh_from_db()
        assert job.status == JobStatus.RENDERING
