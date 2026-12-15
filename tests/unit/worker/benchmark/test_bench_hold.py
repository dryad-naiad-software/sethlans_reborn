# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-4, BM-6: the benchmark's hold on a device (ungated free test, one check-and-set, owner -1)."""
import threading

import pytest

from sethlans_worker_agent.capacity import WorkerCapacity, rebuild
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER, hold, retained_blocks
from tests.unit.worker.executors._fakes import key, profile


@pytest.fixture
def cap():
    return WorkerCapacity(profile(gpu_slot_count=2))  # nothing is cleared: the hold must not care


def test_a_card_is_held_under_the_benchmark_owner_and_released(cap):
    """BM-6: owner -1 in the assignment map; ``release_slot(BENCH_OWNER)`` gives it back."""
    assert hold(cap, key(0)) == (key(0),)
    assert cap.gpu_assignments_snapshot() == {key(0): BENCH_OWNER}
    cap.release_slot(BENCH_OWNER)
    assert cap.gpu_assignments_snapshot() == {}


def test_the_cpu_is_held_in_the_cpu_slot(cap):
    """BM-6: ``cpu`` writes the CPU slot's owner."""
    assert hold(cap, 'cpu') == ('cpu',)
    assert cap._cpu_slot_job_id == BENCH_OWNER


def test_a_combined_slot_holds_every_card(monkeypatch):
    """BM-6: in combined mode the hold of one card takes the whole slot."""
    cap = WorkerCapacity(profile(gpu_slot_count=1, gpu_mode='combined'))
    assert hold(cap, key(0)) == (key(0), key(1))


@pytest.mark.parametrize('owner', [41, -42], ids=['job', 'retained'])
def test_a_held_card_is_never_taken_over(cap, owner):
    """BM-4, BM-6: any other owner, a retained one included, makes ``hold`` return None and write nothing."""
    cap._gpu_assignments[key(0)] = owner
    assert hold(cap, key(0)) is None
    assert cap._gpu_assignments == {key(0): owner}


def test_a_combined_slot_with_one_card_held_is_not_free():
    """BM-4: in combined mode no card of the slot may be held."""
    cap = WorkerCapacity(profile(gpu_slot_count=1, gpu_mode='combined'))
    cap._gpu_assignments[key(1)] = 7
    assert hold(cap, key(0)) is None


def test_the_cpu_is_not_free_for_a_cpu_job_or_an_unreal_job(cap):
    """BM-4: ``cpu`` needs the CPU slot free and no Unreal job holding a card."""
    cap._cpu_slot_job_id = 5
    assert hold(cap, 'cpu') is None
    cap._cpu_slot_job_id = None
    assert cap.reserve_unreal_card(9, key(1)) is not None
    assert hold(cap, 'cpu') is None
    assert hold(cap, key(0)) == (key(0),)  # the other card is free


def test_a_pending_rebuild_or_an_unknown_device_is_not_held(cap, monkeypatch):
    """BM-6: nothing is held for a rebuild that is about to change the signature, or a device not in the profile."""
    assert hold(cap, 'pci:0000:09:00.0') is None
    monkeypatch.setattr(rebuild, 'pending', lambda: True)
    assert hold(cap, key(0)) is None


def test_two_threads_holding_one_device_get_exactly_one_hold(cap):
    """BM-6: the check and the write are one step under the lock."""
    start, results = threading.Barrier(2), []

    def attempt():
        start.wait()
        results.append(hold(cap, key(0)))
    threads = [threading.Thread(target=attempt) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(result is None for result in results) == [False, True]


def test_only_a_retained_owner_parks(cap):
    """BM-3a: a retained owner (restart-only) blocks the device; a running job or a benchmark does not park it."""
    cap._gpu_assignments.update({key(0): -42, key(1): 3})
    cap._cpu_slot_job_id = BENCH_OWNER
    assert retained_blocks(cap, key(0)) and not retained_blocks(cap, key(1)) and not retained_blocks(cap, 'cpu')
    cap._cpu_slot_job_id = -6
    assert retained_blocks(cap, 'cpu')


def test_a_retained_unreal_hold_parks_the_cpu(cap):
    """BM-3a: a retained Unreal hold takes the CPU slot as taken for good, so the CPU benchmark is parked."""
    assert cap.reserve_unreal_card(9, key(1)) is not None
    assert not retained_blocks(cap, 'cpu')
    cap.retain_slots(9)
    assert retained_blocks(cap, 'cpu')


def test_nothing_is_held_after_an_unstoppable_blender(cap):
    """BM-6: with the stuck flag set ``hold`` writes no owner, so no later release can free the stuck device."""
    from sethlans_worker_agent.benchmark import due
    due.set_stuck()
    assert hold(cap, key(0)) is None and hold(cap, 'cpu') is None
    assert cap.gpu_assignments_snapshot() == {} and cap._cpu_slot_job_id is None
