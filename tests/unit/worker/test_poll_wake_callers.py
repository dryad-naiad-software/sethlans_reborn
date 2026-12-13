# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who wakes the loop (RP-3, RP-8): a job thread's real slot release, a resume, an Accept or Enable.

``poll_wake.wake`` is replaced by a spy; the release, pause and state code run for real with fake
reservations, capacity and config store. No sleep, no network.
"""
import types
from unittest import mock

import pytest

from sethlans_worker_agent import (
    config_store, executors, job_claim, job_lifecycle, job_processor, job_resources, manager_state, poll_wake, worker_pause,
)


@pytest.fixture
def wake(mocker):
    return mocker.patch.object(poll_wake, 'wake')


def _job(renderer_reservation=None, reservation=object()):
    job = {'id': 7, '_renderer_reservation': renderer_reservation}
    if reservation is not None:
        job['_reservation'] = reservation
    return job


def _held(releases=True):
    return types.SimpleNamespace(release=lambda: releases)


def test_the_job_thread_wakes_the_loop_when_its_slot_was_released(wake):
    """RP-3: a job with a reservation, a capacity and a real release wakes the loop once."""
    capacity = mock.Mock()
    assert job_resources.release_and_wake(_job(_held()), capacity) is True
    capacity.release_slot.assert_called_once_with(7)
    wake.assert_called_once_with()


@pytest.mark.parametrize('job, capacity', [
    (_job(_held(releases=False)), mock.Mock()),
    (_job(reservation=None), mock.Mock()),
    (_job(), None),
], ids=['retained-reservation', 'no-reservation', 'no-capacity'])
def test_nothing_is_woken_without_a_real_release(wake, job, capacity):
    """RP-3: a retained renderer reservation, a job that held no slot reservation and a missing capacity wake
    nothing."""
    job_resources.release_and_wake(job, capacity)
    wake.assert_not_called()


def test_a_refused_claim_frees_its_slot_without_waking(wake, mocker):
    """RP-3: a claim the manager refuses releases the slot it reserved through the claim path, which wakes nothing
    (the poll that made it is still running)."""
    slot = types.SimpleNamespace(card_keys=(), device_used='CPU')
    capacity = mock.Mock(reserve_for_job=mock.Mock(return_value=slot))
    selection = types.SimpleNamespace(job={'id': 7, 'name': 'j', 'render_device': 'CPU'}, capacity_mode='slot',
                                      renderer_reservation=None)
    mocker.patch.object(job_claim, '_shutdown_requested', return_value=False)
    mocker.patch.object(job_claim.api_handler, 'claim_job', return_value=False)
    mocker.patch.object(job_claim.job_selection, 'record_claim_refused')

    assert job_claim.claim_selected(selection, capacity, worker_id=1) is None

    capacity.release_slot.assert_called_once_with(7)
    wake.assert_not_called()


def test_a_dispatch_failure_frees_the_slot_without_waking(wake, mocker):
    """RP-3: a job whose thread could not start releases its slot through the failure path, which wakes nothing."""
    capacity = mock.Mock()
    mocker.patch.object(executors, 'supports_release', return_value=False)
    job_resources.release_after_dispatch_failure(_job(_held()), capacity)
    capacity.release_slot.assert_called_once_with(7)
    wake.assert_not_called()


def test_the_lifecycle_wakes_once_and_the_safety_net_does_not_wake_again(wake, mocker):
    """RP-3: ``_execute_and_release`` wakes after the executor ends; ``release_after_job`` then sees
    ``RESOURCES_RELEASED`` and wakes nothing more."""
    capacity = mock.Mock()
    mocker.patch.object(executors, 'get_executor').return_value.execute.return_value = 'done'
    mocker.patch.object(job_processor, 'get_worker_capacity', return_value=capacity)
    job = _job(_held())

    job_lifecycle._execute_and_release(job, capacity, mock.Mock())
    job_resources.release_after_job(job)

    wake.assert_called_once_with()
    capacity.release_slot.assert_called_once_with(7)


def test_the_safety_net_wakes_when_the_inner_release_never_ran(wake, mocker):
    """RP-3: an exception before the lifecycle's release leaves the release to ``release_after_job``, which wakes."""
    mocker.patch.object(job_processor, 'get_worker_capacity', return_value=mock.Mock())
    job_resources.release_after_job(_job(_held()))
    wake.assert_called_once_with()


@pytest.fixture
def store(mocker):
    return mocker.patch.object(config_store, 'set')


def test_resume_wakes_outside_the_lock_and_pause_does_not(wake, store):
    """RP-8: ``resume()`` wakes the loop after its saved change, with ``_lock`` released; ``pause()`` wakes nothing."""
    wake.side_effect = lambda: pytest.fail('lock held') if worker_pause._lock.locked() else None
    worker_pause.pause()
    wake.assert_not_called()
    worker_pause.resume()
    wake.assert_called_once_with()


def test_a_resume_while_not_paused_wakes_nothing(wake, store):
    """RP-8: only a resume from paused wakes the loop."""
    worker_pause.resume()
    wake.assert_not_called()


def test_a_resume_that_cannot_be_saved_wakes_nothing(wake, store):
    """RP-8: a failed save raises and changes nothing, so no wake."""
    worker_pause.pause()
    store.side_effect = OSError('disk')
    with pytest.raises(worker_pause.PauseSaveError):
        worker_pause.resume()
    wake.assert_not_called()


@pytest.mark.parametrize('before', [manager_state.PENDING, manager_state.DISABLED])
def test_an_accept_or_enable_wakes_outside_the_lock(wake, before):
    """RP-8: ``set_state(ACCEPTED)`` from pending or disabled wakes the loop with the state lock released."""
    manager_state.set_state(before)
    wake.side_effect = lambda: pytest.fail('lock held') if manager_state._lock.locked() else None
    manager_state.set_state(manager_state.ACCEPTED)
    wake.assert_called_once_with()


@pytest.mark.parametrize('before, new', [
    (manager_state.UNKNOWN, manager_state.ACCEPTED),
    (manager_state.NOT_ENROLLED, manager_state.ACCEPTED),
    (manager_state.ACCEPTED, manager_state.ACCEPTED),
    (manager_state.ACCEPTED, manager_state.PENDING),
    (manager_state.ACCEPTED, manager_state.DISABLED),
    (manager_state.PENDING, manager_state.DISABLED),
])
def test_every_other_state_change_wakes_nothing(wake, before, new):
    """RP-8: only a change to accepted from pending or disabled wakes."""
    manager_state.set_state(before)
    manager_state.set_state(new)
    wake.assert_not_called()
