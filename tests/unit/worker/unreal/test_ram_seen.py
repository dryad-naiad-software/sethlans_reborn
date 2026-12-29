# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the RAM gate learns from real launches and from a job stopped for low main memory (#803): the figures raise the
need of the next claim, and no second Unreal job is taken for a while.
"""
import logging
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.capacity import WorkerCapacity
from sethlans_worker_agent.unreal_executor import ram_seen
from sethlans_worker_agent.unreal_executor.job_ram import PhaseRam
from sethlans_worker_agent.unreal_executor.runner_ram import PhaseRam as Launch
from tests.unit.worker.executors._fakes import profile
from tests.unit.worker.unreal._executor_fakes import job, machine_result
from tests.unit.worker.unreal._job_run_world import World
from tests.unit.worker.unreal._low_memory import Clock, Pair
from tests.unit.worker.unreal.test_ram_gate import LOGGER, readers, reserver
from tests.unit.worker.unreal.test_ram_need import RAM
from tests.unit.worker.unreal.test_reserve_card import OTHER_KEY


def run(phase, ws=None, commit=None):
    return SimpleNamespace(phase=phase, outcome=SimpleNamespace(ram=Launch(ws, commit)))


@pytest.fixture
def cap():
    return WorkerCapacity(profile(gpu_slot_count=0))


def _need(cap, *runs, seen_by, asked_by):
    """Note ``runs`` for a claim of ``seen_by``; the need of a later claim of ``asked_by``."""
    r = reserver(cap, ram_readers=readers())
    first = r.try_reserve(seen_by)
    ram_seen.note(first.params, first.gate, runs)
    first.release()
    return r.try_reserve(asked_by).ram_need


class TestTheNeed:

    def test_a_memory_test_stopped_in_its_warm_up_needs_what_it_used(self, cap):
        """#803: it has no measured figure, so without this the default would let it in again at once."""
        pilot = {'kind': 'pilot', 'job_id': 7}
        need = _need(cap, run('warmup', 30000, 50000), seen_by=job(**pilot), asked_by=job(**pilot))
        assert (need.ws_mb, need.commit_mb) == (30000, 50000)
        assert need.render_ws_mb == 16384   # the default: its render was never reached

    def test_a_render_raises_its_result_for_every_job_of_it(self, cap):
        """#803: the memory test renders a few frames only."""
        need = _need(cap, run('render', 20000, 45000), run('render', 25000, 30000),
                     seen_by=job(job_id=1, unreal_machine_results=[machine_result(ram=RAM)]),
                     asked_by=job(job_id=2, unreal_machine_results=[machine_result(ram=RAM)]))
        assert (need.render_ws_mb, need.render_commit_mb) == (25000, 45000)
        assert (need.ws_mb, need.commit_mb) == (25000, 45000)

    @pytest.mark.parametrize('ram, other', [(RAM, {'measurement_id': 2}), (None, {})],
                             ids=['a new memory test', 'a result without RAM figures'])
    def test_other_work_is_not_raised(self, cap, ram, other):
        """#803: figures belong to the result they were seen with, or to the job when it has none."""
        need = _need(cap, run('render', 60000, 90000),
                     seen_by=job(job_id=1, unreal_machine_results=[machine_result(ram=ram)]),
                     asked_by=job(job_id=2, unreal_machine_results=[machine_result(ram=ram, **other)]))
        assert need.ws_mb < 60000

    def test_a_smaller_or_unknown_figure_lowers_nothing(self, cap):
        """#803."""
        data = dict(unreal_machine_results=[machine_result(ram=RAM)])
        need = _need(cap, run('render', 100, None), run('prep'), seen_by=job(**data), asked_by=job(**data))
        assert (need.render_ws_mb, need.render_commit_mb) == (7500, 17600)

    def test_only_the_newest_entries_are_kept(self, monkeypatch):
        """#803: a worker that runs for months."""
        monkeypatch.setattr(ram_seen, 'MAX_ENTRIES', 2)
        jobs = [SimpleNamespace(job_id=n) for n in (1, 2, 3)]
        for params in (*jobs[:2], jobs[0], jobs[2]):
            ram_seen.note(params, None, [run('prep', 5, 5)])
        assert [bool(ram_seen.figures(params, None)) for params in jobs] == [True, False, True]

    def test_a_stopped_job_leaves_its_figures(self, tmp_path, monkeypatch):
        """#803: noted by the job itself, on every way it ends."""
        from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict
        w = World(tmp_path, monkeypatch)

        def stopped(_job):
            w.runner.runs.append(run('warmup', 30000, 50000))
            raise LocalConflict('main_memory_low', 'low')
        w.flow_action = stopped
        monkeypatch.setattr('sethlans_worker_agent.unreal_executor.job_run.job_run_summary.from_runner', lambda *a: None)
        w.run()
        assert ram_seen.figures(w.params, w.reservation.gate) == {'warmup': PhaseRam(30000, 50000)}


class TestTheHold:

    @staticmethod
    def _stopped():
        pair = Pair(Clock())
        assert pair.ledger.claim_stop('younger')
        pair.ledger.unregister('younger')
        return pair.ledger

    def test_no_second_unreal_job_after_one_was_stopped(self, cap, caplog):
        """#803: with the stopped job gone its memory is free again, so the figures alone would let it back in."""
        cap.reserve_unreal_card(7, OTHER_KEY)
        r = reserver(cap, ram=self._stopped(), ram_readers=readers())
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            assert r.try_reserve(job()) is None
        assert 'ran low on main memory with two of them' in caplog.text

    def test_a_job_beside_a_blender_job_only_is_let_in(self, cap):
        """#803: the hold is running, but no other Unreal job is."""
        ledger = self._stopped()
        ledger.unregister('older')
        ledger.register_blender(5)
        reservation = reserver(cap, ram=ledger, ram_readers=readers()).try_reserve(job())
        assert reservation is not None and ledger.second_held()   # held again from now on: it runs
