# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The claim names the device the worker really reserved for the job (#881)."""

from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import api_handler, job_processor, job_selection

from ._fakes import FAKE_UNREAL_CARD, blender_job, install_capacity, key, unreal_job


@pytest.fixture
def sent(mocker):
    """The body of every claim sent; the manager refuses each of them."""
    bodies = []

    def answer(method, url, **kwargs):
        bodies.append(kwargs['json'])
        return MagicMock(status_code=409)
    mocker.patch.object(api_handler, '_retry_request', side_effect=answer)
    mocker.patch.object(api_handler, 'handle_auth_response', return_value=False)
    mocker.patch.object(job_processor, '_build_poll_params', return_value={})
    return bodies


def _claim(mocker, job):
    mocker.patch.object(api_handler, 'poll_for_available_jobs', return_value=[job])
    job_processor.poll_and_claim_job(worker_id=5)


@pytest.mark.parametrize('slots, job, device', [
    ({'gpu_slot_count': 2}, blender_job(), {'kind': 'gpu', 'card_keys': [key(0)]}),
    ({'gpu_mode': 'combined'}, blender_job(), {'kind': 'gpu', 'card_keys': [key(0), key(1)]}),
    ({}, blender_job(device='CPU'), {'kind': 'cpu', 'card_keys': []}),
    ({}, unreal_job(), {'kind': 'gpu', 'card_keys': [FAKE_UNREAL_CARD]}),
], ids=['one-of-two', 'both-together', 'processor', 'unreal'])
def test_the_claim_names_the_reserved_device(mocker, fake_unreal, sent, slots, job, device):
    """#881: one card, all cards of a combined slot, the processor, the card of an Unreal job."""
    install_capacity(**slots)
    _claim(mocker, job)
    assert [(body['worker_id'], body['device']) for body in sent] == [(5, device)]


def test_a_second_attempt_names_its_own_card(mocker, fake_unreal, sent):
    """#881: the first card was taken by another job between the two attempts."""
    capacity = install_capacity(gpu_slot_count=2)
    _claim(mocker, blender_job(1))
    assert capacity.reserve_for_job(99, 'GPU').card_keys == (key(0),)
    job_selection.reset_for_tests()  # its pause after the refusal is over
    _claim(mocker, blender_job(1))
    assert [body['device']['card_keys'] for body in sent] == [[key(0)], [key(1)]]
