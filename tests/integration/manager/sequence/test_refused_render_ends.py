# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: a job that was only given back (refused, or the graphics card was full) ends when no machine can
take it any more, and only then (#793).

A ``fits`` result of a machine that is disabled or refuses the project hides it from the fits-nowhere stop.
"""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.models import Job, JobFailure, UnrealMeasurement, Worker
from workers.services.machine_sweep import ensure_for_worker

from ..fits_nowhere_helpers import error_of, go_offline
from ..job_retry_helpers import state
from ..machine_test_helpers import pair_record, render_job
from ..unreal_pilot_helpers import claim, fits_record, ready_worker
from .refusal_helpers import NOBODY, REASON, refuse
from .system_helpers import report

pytestmark = pytest.mark.django_db

CRASH = 'Unreal render failed.'
FULL = f"The graphics card's memory was full, and no computer of the farm can render this now: {CRASH}"
COUNTED = "Failed on 1 machine: boom; no other machine is available to retry it on."


def _tested(job, worker, kind='refused', status='ERROR'):
    """``worker``'s newest memory test of the job's key: refused, crashed (``machine``) or not ended."""
    UnrealMeasurement.objects.filter(worker=worker, current=True).update(current=False)
    record = pair_record(job.asset, job.unreal_target_sha256, worker, pilot=status, error=REASON)
    if status == 'ERROR':
        JobFailure.objects.create(job=record.pilot_job, worker=worker, worker_name=worker.name, kind=kind)


def _disable(worker):
    Worker.objects.filter(pk=worker.pk).update(disabled_at=timezone.now())


@pytest.fixture
def refused(unreal, worker_with_token, refusal_other):
    """A render the first machine refused; the other machine holds a result that fits."""
    worker, client = worker_with_token
    job = render_job(unreal)
    for each in (ready_worker(worker), refusal_other[0]):
        fits_record(unreal, job.unreal_target_sha256, each)
    assert claim(client, job, worker).status_code == 200
    refuse(client, job)
    return job


class TestRefusedRender:

    @pytest.mark.parametrize('out', [
        lambda worker, job: _disable(worker), lambda worker, job: report(worker, refused_assets=[job.asset_id]),
    ], ids=['disabled', 'refuses-the-project'])
    def test_a_result_of_a_machine_that_is_out_keeps_no_job_waiting(self, refused, worker_with_token, refusal_other, out):
        """#793: it ends with the reason of the refusal, without a machine's name."""
        _tested(refused, worker_with_token[0])
        out(refusal_other[0], refused)
        ensure_for_worker(worker_with_token[0].pk)
        assert (state(refused)[0], error_of(refused)) == ('ERROR', NOBODY)

    def test_a_machine_that_is_only_offline_keeps_it(self, refused, worker_with_token, refusal_other):
        """#793"""
        _tested(refused, worker_with_token[0])
        go_offline(refusal_other[0])
        ensure_for_worker(worker_with_token[0].pk)
        assert state(refused)[0] == 'QUEUED'

    @pytest.mark.parametrize('running', [False, True], ids=['due', 'running'])
    def test_the_own_test_of_the_refusing_machine_comes_first(self, refused, worker_with_token, refusal_other, running):
        """#793"""
        if running:
            _tested(refused, worker_with_token[0], status='RENDERING')
        _disable(refusal_other[0])
        ensure_for_worker(worker_with_token[0].pk)
        assert state(refused)[0] == 'QUEUED'


class TestTheMemoryTestOfTheOtherMachine:

    @pytest.fixture
    def given_back(self, unreal, worker_with_token, refusal_other):
        """``make(*kinds)``: a waiting render with these failure rows; its first machine is out of the question."""
        def make(*kinds):
            job = render_job(unreal)
            _tested(job, ready_worker(worker_with_token[0]))
            for kind in kinds:
                JobFailure.objects.create(job=job, worker=worker_with_token[0], worker_name='gone', kind=kind, error=CRASH)
            return job
        return make

    @pytest.mark.parametrize('kinds, test, ends', [
        (('refused',), 'machine', False), (('card_full',), 'machine', False),
        (('refused',), 'refused', True), (('card_full',), 'refused', True),
        (('machine',), 'machine', True), (('refused', 'machine'), 'machine', True), ((), 'refused', False),
    ], ids=['refused-and-crashed', 'full-and-crashed', 'refused-and-refused', 'full-and-refused', 'counted-and-crashed',
            'both-and-crashed', 'never-tried'])
    def test_a_crashed_test_can_be_repeated_a_refused_one_not(self, given_back, refusal_other, kinds, test, ends):
        """#793: a job with a counted try ends as before."""
        job = given_back(*kinds)
        _tested(job, refusal_other[0], test)
        ensure_for_worker(refusal_other[0].pk)
        assert state(job)[0] == ('ERROR' if ends else 'QUEUED')


@pytest.mark.parametrize('rows, text', [
    ([('refused', REASON), ('card_full', CRASH)], FULL),
    ([('card_full', CRASH), ('refused', REASON)], NOBODY),
    ([('machine', 'boom'), ('refused', REASON)], COUNTED),
    ([('card_full', CRASH), ('machine', 'boom')], COUNTED),
], ids=['refused-then-full', 'full-then-refused', 'counted-then-refused', 'full-then-counted'])
def test_the_text_of_a_mixed_history(unreal, worker_with_token, refusal_other, rows, text):
    """#793: a counted try gives the text, else the last way the job came back."""
    worker = ready_worker(worker_with_token[0])
    job = render_job(unreal)
    _tested(job, worker)
    _tested(job, refusal_other[0])
    for number, (kind, error) in enumerate(rows):
        JobFailure.objects.create(job=job, worker=worker, worker_name=worker.name, kind=kind, error=error,
                                  failed_at=timezone.now() + timedelta(seconds=number))
    ensure_for_worker(worker.pk)
    assert (Job.objects.get(pk=job.pk).status, error_of(job)) == ('ERROR', text)
