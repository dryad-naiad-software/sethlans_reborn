# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a worker refuses a job because its machine cannot do this work at all (#751, UL-PIC-4).

``failure_kind="refused"``: no try is counted, the other machines still get the job, and nothing can loop.
"""

import pytest

from workers.models import JobFailure, UnrealMeasurement

from ..fits_nowhere_helpers import GPU_TOTAL, LOWER, check_key, dnf_record, error_of, go_offline, stop_text
from ..job_retry_helpers import blender_job, blender_worker, fail_on, failure_rows, patch_error, state
from ..machine_test_helpers import KIND_AMD, KIND_OTHER, pair_record, render_job
from ..unreal_helpers import unreal_asset
from ..unreal_pilot_helpers import claim, claimed_pilot, fits_record, ready_worker
from .refusal_helpers import REASON, REFUSED, job_of, refuse
from .sequence_helpers import poll_ids
from .system_helpers import beat

pytestmark = pytest.mark.django_db


@pytest.fixture
def piece(unreal, worker_with_token):
    """A render ``worker_with_token`` claimed and fits."""
    worker, client = worker_with_token
    ready_worker(worker)
    job = render_job(unreal)
    fits_record(unreal, job.unreal_target_sha256, worker)
    assert claim(client, job, worker).status_code == 200
    return job


def verdicts(worker):
    rows = UnrealMeasurement.objects.filter(worker=worker, current=True).order_by('pk')
    return list(rows.values_list('verdict', 'stale_reason'))


class TestRender:

    def test_back_in_the_queue_without_a_counted_try(self, admin_client, piece, worker_with_token, refusal_other):
        """#751, UL-PIC-4: also with no other machine that fits; the machine tests itself before it gets it again."""
        worker, client = worker_with_token
        refuse(client, piece)
        assert state(piece) == ('QUEUED', None) and error_of(piece) == REFUSED
        assert failure_rows(piece) == [(worker.name, 'refused')]
        data = job_of(admin_client, piece)
        assert (data['retry_count'], data['failed_on']) == (0, [])  # only a mark: the machine may render it later
        assert verdicts(worker) == [('fits', 'job_failed')]
        assert piece.pk not in poll_ids(client)
        fits_record(piece.asset, piece.unreal_target_sha256, refusal_other[0])
        assert piece.pk in poll_ids(refusal_other[1])

    def test_every_fits_result_of_the_project_is_tested_again_and_nothing_else(self, piece, worker_with_token, refusal_other):
        """#751, UL-PIC-4: a covering result (another key) and a derived one would give the job back at once."""
        worker, client = worker_with_token
        key, asset = piece.unreal_target_sha256, piece.asset
        covering = fits_record(asset, 'c' * 64, worker, verdict_source='covered')
        derived = fits_record(asset, key, worker, kind=KIND_AMD, verdict_source='reference')
        kept = [
            pair_record(asset, 'd' * 64, worker, pilot='ERROR'), pair_record(asset, 'e' * 64, worker, pilot='RENDERING'),
            pair_record(asset, key, worker, KIND_OTHER, verdict='does_not_fit', stale='try_streaming'),
            pair_record(asset, 'f' * 64, worker, verdict='fits', stale='driver_changed'),
            fits_record(unreal_asset(asset.project, name='Another', archive_path='incoming/b.zip'), key, worker),
            fits_record(asset, key, refusal_other[0]),
        ]
        before = {record.pk: (record.verdict, record.stale_reason, record.current) for record in kept}
        refuse(client, piece)
        now = {record.pk: record for record in UnrealMeasurement.objects.all()}
        assert {now[record.pk].stale_reason for record in (covering, derived)} == {'job_failed'}
        assert {pk: (now[pk].verdict, now[pk].stale_reason, now[pk].current) for pk in before} == before

    def test_the_mark_does_not_keep_the_machine_away(self, piece, worker_with_token):
        """#751, UL-PIC-4: when its own test passes after all, the machine may take the render again."""
        worker, client = worker_with_token
        refuse(client, piece)
        fits_record(piece.asset, piece.unreal_target_sha256, worker)
        assert piece.pk in poll_ids(client)
        assert claim(client, piece, worker).status_code == 200

    def test_the_second_refusal_is_a_counted_failure(self, admin_client, piece, worker_with_token, refusal_other):
        """#751, UL-PIC-4: refused, tested with success, refused again: the machine is out, so nothing loops."""
        worker, client = worker_with_token
        for each in (worker, refusal_other[0]):
            fits_record(piece.asset, piece.unreal_target_sha256, each)
        refuse(client, piece)
        fits_record(piece.asset, piece.unreal_target_sha256, worker)
        assert claim(client, piece, worker).status_code == 200
        refuse(client, piece)
        assert failure_rows(piece) == [(worker.name, 'refused'), (worker.name, 'machine')]
        data = job_of(admin_client, piece)
        assert (data['retry_count'], data['failed_on']) == (1, [worker.name])
        fits_record(piece.asset, piece.unreal_target_sha256, worker)
        assert claim(client, piece, worker).status_code == 409
        assert fail_on(*refusal_other, piece).status_code == 200
        assert error_of(piece).startswith('Failed on 2 machines: boom')  # the refusal is not a third


def test_a_reason_without_a_full_stop_gets_one(piece, worker_with_token):
    """#751: another sentence follows it in the routing note."""
    patch_error(worker_with_token[1], piece, 'No ray tracing', failure_kind='refused')
    assert error_of(piece) == 'A computer of the farm refused this job: No ray tracing.'


def test_a_refused_pilot_is_a_failed_test(admin_client, unreal, worker_with_token):
    """#751, UL-PIC-4: stored as sent, with its own kind."""
    worker, client = worker_with_token
    pilot = claimed_pilot(admin_client, unreal, worker, client)
    refuse(client, pilot)
    assert state(pilot)[0] == 'ERROR' and error_of(pilot) == REASON
    assert failure_rows(pilot) == [(worker.name, 'refused')]


def test_a_refusal_that_comes_twice_is_stored_once(piece, worker_with_token):
    """#751, UL-PIC-4: the worker sends it again when the answer was lost; it is not a second refusal."""
    worker, client = worker_with_token
    refuse(client, piece)
    assert patch_error(client, piece, REASON, failure_kind='refused').status_code == 409
    assert failure_rows(piece) == [(worker.name, 'refused')]


def test_a_blender_job_cannot_be_refused(make_worker_client, asset):
    """#751, UL-PIC-4: it is a machine failure and counts as one."""
    a, a_client = blender_worker(make_worker_client, 'refuse-a')
    blender_worker(make_worker_client, 'refuse-b')
    job = blender_job(asset)
    fail_on(a, a_client, job, failure_kind='refused')
    assert failure_rows(job) == [(a.name, 'machine')] and error_of(job) != REFUSED


class TestFitsNowhere:

    @pytest.fixture
    def key(self, unreal, worker_with_token, refusal_other):
        """A queued render; one machine refused its test, the other is not tried."""
        job, worker = render_job(unreal), ready_worker(worker_with_token[0])
        record = pair_record(unreal, job.unreal_target_sha256, worker, pilot='ERROR', error=REASON)
        JobFailure.objects.create(job=record.pilot_job, worker=worker, worker_name=worker.name, kind='refused')
        return job

    @pytest.mark.parametrize('sweeper', [0, 1], ids=['refusing-machine', 'small-machine'])
    def test_a_refused_card_and_a_card_that_is_too_small(self, key, worker_with_token, refusal_other, sweeper,
                                                         django_capture_on_commit_callbacks):
        """#751, UL-PIC-4: the refusal lasts, so either heartbeat stops the render; the text has the measured card."""
        dnf_record(key.asset, key.unreal_target_sha256, refusal_other[0])
        worker, client = (worker_with_token, refusal_other)[sweeper][:2]
        beat(client, worker, django_capture_on_commit_callbacks)
        assert state(key)[0] == 'ERROR' and error_of(key) == stop_text(GPU_TOTAL, LOWER)

    def test_only_refused_cards_wait_for_retry(self, key, refusal_other):
        """#751, UL-PIC-4: "does not fit" would be wrong; and a test that failed otherwise still blocks the stop."""
        go_offline(refusal_other[0])
        assert check_key(key) == 0
        ready_worker(refusal_other[0])
        dnf_record(key.asset, key.unreal_target_sha256, refusal_other[0])
        JobFailure.objects.update(kind='machine')
        assert check_key(key) == 0
