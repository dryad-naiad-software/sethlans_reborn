# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-10: a device takes no Blender job until its benchmark has passed (the worker's gate)."""
import dataclasses

import pytest

from sethlans_worker_agent.benchmark import due
from sethlans_worker_agent.capacity import WorkerCapacity
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER, hold
from tests.unit.worker.executors._fakes import key, profile


def _cap(**kwargs):
    cap = WorkerCapacity(profile(**kwargs))
    return cap, due.settings_signature(cap.profile)


def test_nothing_is_cleared_before_an_answer():
    """BM-10: no answer yet, no row, a failed row: no slot, no preference, no reservation."""
    cap, _ = _cap(gpu_slot_count=2)
    assert cap.free_device_prefs() == [] and cap.is_full()
    assert cap.reserve_for_job(1, 'ANY') is None


def test_split_mode_with_only_the_cpu_cleared_takes_cpu_and_any_jobs_on_the_cpu():
    """BM-10: prefs CPU and ANY; an ANY job is reserved on the CPU slot."""
    cap, sig = _cap(gpu_slot_count=2)
    cap.set_cleared(sig, {'cpu'})
    assert cap.free_device_prefs() == ['CPU', 'ANY']
    assert cap.reserve_for_job(1, 'GPU') is None
    assert cap.reserve_for_job(1, 'ANY').device_used == 'CPU'


def test_split_mode_gives_a_gpu_job_the_cleared_card():
    """BM-10: the second card is cleared and the first is not: the GPU job gets the second."""
    cap, sig = _cap(gpu_slot_count=2)
    cap.set_cleared(sig, {key(1)})
    assert cap.free_device_prefs() == ['GPU', 'ANY']
    assert cap.reserve_for_job(1, 'GPU').card_keys == (key(1),)
    assert cap.reserve_for_job(2, 'GPU') is None  # the other card has not passed


def test_a_card_that_passed_without_the_cpu_takes_no_cpu_job():
    """BM-10: a cleared card, an uncleared CPU: GPU and ANY (on the card), no CPU."""
    cap, sig = _cap(gpu_slot_count=1)
    cap.set_cleared(sig, {key(0)})
    assert cap.free_device_prefs() == ['GPU', 'ANY']
    assert cap.reserve_for_job(1, 'CPU') is None
    assert cap.reserve_for_job(1, 'ANY').device_used == 'GPU'


def test_combined_mode_needs_every_card_cleared():
    """BM-10: one card that has not passed closes the GPU slot."""
    cap, sig = _cap(gpu_slot_count=1, gpu_mode='combined')
    cap.set_cleared(sig, {key(0)})
    assert cap.reserve_for_job(1, 'GPU') is None
    cap.set_cleared(sig, {key(0), key(1)})
    assert cap.reserve_for_job(1, 'GPU').card_keys == (key(0), key(1))


def test_a_slot_rebuild_empties_the_gate():
    """BM-10: the cleared set counts only for the signature it was matched with."""
    cap, sig = _cap(gpu_slot_count=1)
    cap.set_cleared(sig, {key(0), 'cpu'})
    assert cap.free_device_prefs() == ['GPU', 'CPU', 'ANY']
    cap._profile = dataclasses.replace(cap.profile, cpu_threads_effective=2)
    assert cap.free_device_prefs() == [] and cap.is_full()


def test_a_device_that_loses_its_clearance_keeps_its_job():
    """BM-10: the gate stops no running job, it only gives no new slot."""
    cap, sig = _cap(gpu_slot_count=1)
    cap.set_cleared(sig, {key(0)})
    assert cap.reserve_for_job(7, 'GPU') is not None
    cap.set_cleared(sig, set())
    assert cap.gpu_assignments_snapshot() == {key(0): 7}


@pytest.mark.parametrize('owner', ['benchmark', 'unreal'])
def test_the_benchmark_and_unreal_holds_are_not_gated(owner):
    """BM-10: neither the benchmark's hold nor an Unreal hold needs a cleared device."""
    cap, _ = _cap(gpu_slot_count=2)
    if owner == 'benchmark':
        assert hold(cap, key(0)) is not None
        assert cap.gpu_assignments_snapshot() == {key(0): BENCH_OWNER}
    else:
        assert cap.can_take_unreal((key(0),)) and cap.reserve_unreal_card(5, key(0)) is not None
