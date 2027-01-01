# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker sends the claim it speaks for with its job writes (issue #224)."""

import re
from unittest.mock import MagicMock

import pytest
import requests

from sethlans_worker_agent import api_handler, claim_generation
from shared.claim_header import CLAIM_GENERATION_HEADER

CPU = {'kind': 'cpu', 'card_keys': []}


@pytest.fixture(autouse=True)
def _no_claims():
    claim_generation.clear()
    yield
    claim_generation.clear()


def _response(body, status_code=200):
    response = MagicMock(status_code=status_code)
    response.json.return_value = body
    return response


def test_claim_answer_is_sent_back_with_status_and_yield(mocker):
    """#224: the claim answer's generation goes on every later write of that job."""
    mocker.patch.object(api_handler, 'get_auth_headers', return_value={'Authorization': 'Token t'})
    mocker.patch.object(api_handler, 'handle_auth_response', return_value=False)
    send = mocker.patch.object(api_handler, '_retry_request', return_value=_response({'claim_generation': 3}))

    assert api_handler.claim_job(7, 1, CPU) is True
    api_handler.update_job_status(7, {'status': 'DONE'})
    api_handler.post_yield_requeue(7, 'manual_override')
    api_handler.update_job_status(8, {'status': 'DONE'})

    sent = [call.kwargs['headers'].get(CLAIM_GENERATION_HEADER) for call in send.call_args_list]
    assert sent == [None, '3', '3', None]


def test_a_repeated_claim_carries_the_same_key(mocker):
    """#898: the manager tells the claim sent again after a late answer from a second claim by its key."""
    mocker.patch.object(api_handler.time, 'sleep')
    session = mocker.patch.object(api_handler, 'get_session').return_value
    granted = _response({'claim_generation': 1})
    session.request.side_effect = [requests.exceptions.ReadTimeout(), granted, granted]

    assert api_handler.claim_job(7, 1, CPU) is True
    assert api_handler.claim_job(8, 1, CPU) is True

    first, again, other = [call.kwargs['json']['claim_key'] for call in session.request.call_args_list]
    assert first == again != other
    assert re.fullmatch('[0-9a-f]{32}', first)


@pytest.mark.parametrize('body', [{}, {'claim_generation': 'x'}, {'claim_generation': True}],
                         ids=['missing', 'text', 'bool'])
def test_unusable_claim_answer_replaces_the_old_number_with_none(body):
    """#224: a later claim never leaves the earlier one's number behind."""
    claim_generation.record(7, _response({'claim_generation': 2}))
    claim_generation.record(7, _response(body))
    assert claim_generation.header(7) == {}


@pytest.mark.parametrize('release', ['after_job', 'after_dispatch_failure'])
def test_releasing_the_claim_drops_its_number_after_the_last_write(mocker, release):
    """#224: the entry goes with the run; the dispatch-failure release still sends it."""
    from sethlans_worker_agent import executors, job_resources

    claim_generation.record(9, _response({'claim_generation': 4}))
    sent = []
    mocker.patch.object(executors, 'supports_release', return_value=True)
    mocker.patch.object(job_resources, '_release_on_manager',
                        side_effect=lambda job_id, reason: sent.append(claim_generation.header(job_id)))
    mocker.patch.object(job_resources, 'release_reservations', return_value=False)
    job = {'id': 9, job_resources.RESOURCES_RELEASED: True}

    if release == 'after_job':
        job_resources.release_after_job(job)
    else:
        job_resources.release_after_dispatch_failure(job, None)
        assert sent == [{CLAIM_GENERATION_HEADER: '4'}]

    assert claim_generation.header(9) == {}


def test_a_newer_claims_number_survives_the_older_runs_release():
    """#224: the job can be claimed again before the older thread drops its entry."""
    claim_generation.record(9, _response({'claim_generation': 5}))
    claim_generation.forget(9, 4)
    assert claim_generation.header(9) == {CLAIM_GENERATION_HEADER: '5'}


def test_the_number_is_dropped_before_the_job_can_be_claimed_again(mocker):
    """#224: ``forget_job`` frees the id for the poll thread, so the entry is gone by then."""
    from sethlans_worker_agent import job_resources

    claim_generation.record(9, _response({'claim_generation': 4}))
    seen = []
    mocker.patch.object(job_resources, 'forget_job',
                        side_effect=lambda job, unfinished: seen.append(claim_generation.header(9)))

    job_resources.release_after_job({'id': 9, job_resources.RESOURCES_RELEASED: True})

    assert seen == [{}]
