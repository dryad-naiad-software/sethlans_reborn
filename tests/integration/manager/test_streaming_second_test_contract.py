# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Contract: the second memory test with texture streaming on, the worker's code against the manager's (#732).

The payloads the manager makes go through the worker's own ``validate_job_data``; the bodies come from the
worker's ``pilot.measure`` and ``pilot.report_body`` and go to the real ``pilot-result/``.
"""
import json

import pytest

from sethlans_worker_agent.gpu_memory.types import make_gpu
from sethlans_worker_agent.unreal_executor import machine_results, pilot
from sethlans_worker_agent.unreal_executor.job_params import validate_job_data
from shared.unreal.validation import overrides_sha256
from tests.unit.worker.unreal._executor_fakes import phase_run, trace

from .machine_test_helpers import heartbeat, render_job
from .streaming_helpers import newest_pilot, post
from .unreal_helpers import BUILD, card_key_of, unreal_asset
from .unreal_pilot_helpers import DRIVER, JOBS, KIND, ready_worker

TOTAL, LINE, BASELINE = 32607, 30324, 1000  # the card ``ready_worker`` reports


def worker_body(used, forced, csv=None, **words):
    """The worker's body for a render that peaked with ``used`` MB of the card in use."""
    metrics = pilot.measure([phase_run('render', {0: BASELINE}, {0: BASELINE}, trace({0: used}, total=TOTAL))], csv,
                            streaming_forced=forced)
    body = pilot.report_body(metrics, make_gpu(0, 'NVIDIA GeForce RTX 5090', TOTAL, 0, 0, card_key=card_key_of(0)),
                             prep_s=24.1, warmup_s=800.2, render_s=1380.5, frames=23, engine_build=BUILD,
                             overrides_sha256=overrides_sha256({}), summary='s', card_kind=KIND, driver_version=DRIVER,
                             streaming_possible=not forced, **words)
    return json.loads(json.dumps(body))


def as_the_worker_reads(client, job):
    """The job's payload as JSON: what the worker polls."""
    resp = client.get(f'{JOBS}{job.pk}/')
    assert resp.status_code == 200, resp.data
    return json.loads(resp.content)


@pytest.mark.django_db
@pytest.mark.parametrize('used,csv,verdict,peak', [
    (LINE - 512, None, 'fits', LINE - BASELINE),                    # the reserve fills it up to the line
    (LINE - 511, None, 'does_not_fit', LINE - BASELINE + 1),        # only the reserve does not fit
    (20000, LINE - BASELINE - 512, 'fits', LINE - BASELINE),        # on the capture's figure
])
def test_both_tests_and_the_job_after_them(worker_with_token, django_capture_on_commit_callbacks, used, csv, verdict,
                                           peak):
    worker, client, asset = ready_worker(worker_with_token[0]), worker_with_token[1], unreal_asset()
    job = render_job(asset)
    heartbeat(client, worker, django_capture_on_commit_callbacks)
    first = newest_pilot(asset, worker)
    assert validate_job_data(as_the_worker_reads(client, first)).seq.force_streaming is False
    post(client, worker, first, worker_body(LINE, False, game_overrides='implicit', texture_streaming='off'),
         django_capture_on_commit_callbacks)

    heartbeat(client, worker, django_capture_on_commit_callbacks)
    second = newest_pilot(asset, worker)
    assert second != first and validate_job_data(as_the_worker_reads(client, second)).seq.force_streaming is True
    record = post(client, worker, second,
                  worker_body(used, True, csv, game_overrides='preset', texture_streaming='fully_load'),
                  django_capture_on_commit_callbacks)
    assert (record.verdict, record.peak_mb, record.streaming_reserve_mb) == (verdict, peak, 512)
    if verdict == 'fits':
        results = machine_results.parse('render', as_the_worker_reads(client, job)['unreal_machine_results'])
        assert [(result.peak_mb, result.streaming_forced) for result in results] == [(peak, True)]
