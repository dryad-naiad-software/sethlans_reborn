# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The way of a job that is ended for low main memory (#803): the runner ends its processes, the launch raises a local
conflict of its own reason, and the job is handed back with its cache kept. A stop that was asked for wins, and a
render that is done is left to end by itself.
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import audio_offset_step
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict, SurvivorsLeft
from sethlans_worker_agent.unreal_executor.runner_ram import RamTarget
from sethlans_worker_agent.unreal_executor.runner_types import RENDER_SUCCESS
from tests.unit.worker.unreal._executor_fakes import outcome
from tests.unit.worker.unreal._job_run_world import World as JobWorld
from tests.unit.worker.unreal._low_memory import Pair
from tests.unit.worker.unreal._process_runner_world import World
from tests.unit.worker.unreal.sequence.test_audio_flow import _flow
from tests.unit.worker.unreal.test_phases_and_recovery import runner

QUIT_LINE = 'LogWindows: FPlatformMisc::RequestExitWithStatus(0, 0, <NoCallSiteInfo>)'


@pytest.fixture
def world(tmp_path):
    """A launch of the younger claim on a computer without memory; the older one publishes on every round."""
    w = World(tmp_path)
    w.pair = Pair(w.clock)
    w.pair.memory.ram = 0
    scenario = w.scenario
    w.scenario = lambda tick: (w.pair.publish('older'), scenario(tick))
    w.low = lambda **kw: w.spec(memory_watch=w.pair.watch(), ram_target=RamTarget(w.pair.ledger, 'younger'), **kw)
    return w


class TestRunner:

    def test_the_launch_is_ended_and_its_exit_confirmed(self, world):
        """#803."""
        result = world.run(world.low())
        assert (result.reason, result.survivors) == ('main_memory_low', ()) and 10 <= result.wall_s <= 14
        assert 'ran low on main memory' in result.detail and not world.root.alive and 'terminate' in world.api.calls
        assert not world.pair.ledger.snapshot()['younger'].in_launch

    @pytest.mark.parametrize('cause', ['canceled', 'shutdown'])
    def test_a_stop_asked_for_wins(self, world, cause):
        """#803: it is seen in the round that would have ended the job for its memory."""
        spec = world.low(cancel=lambda: cause if world.clock.now >= 110.0 else None)
        assert world.run(spec).reason == cause
        assert not world.pair.ledger.second_held()

    def test_a_finished_render_is_left_to_end_by_itself(self, world):
        """#803."""
        world.steps[2] = lambda: world.log(QUIT_LINE)
        result = world.run(world.low(success_marker=RENDER_SUCCESS))
        assert result.reason == 'exited_after_grace' and not world.pair.ledger.second_held()


class TestLaunch:

    @pytest.mark.parametrize('phase', ['prep', 'warmup', 'render'])
    def test_it_is_a_local_conflict_and_unreal_stays_on(self, phase):
        """#803: not a failed render, and unlike the loopback conflict it does not switch Unreal off."""
        r, calls = runner(outcome(reason='main_memory_low', exit_code=None, detail='low'))
        with pytest.raises(LocalConflict) as info:
            r.launch(phase, 1, SimpleNamespace())
        assert (info.value.reason, info.value.message, calls['disable']) == ('main_memory_low', 'low', [])
        assert [run.phase for run in r.runs] == [phase]   # what it used is still known

    def test_processes_left_behind_win(self):
        """#803: the computer cannot take the job back safely."""
        r, _ = runner(outcome(reason='main_memory_low', survivors=((7, 'UnrealEditor-Cmd.exe'),)))
        with pytest.raises(SurvivorsLeft):
            r.launch('render', 1, SimpleNamespace())

    def test_every_launch_is_watched_but_the_sound_export(self, tmp_path):
        """#803: the export swallows a local conflict, so a stop there would lose the offset and hand nothing back."""
        pair = Pair()
        flow, _fake, _job = _flow(tmp_path)
        flow.runner, calls = runner()
        flow.runner.ram_target = RamTarget(pair.ledger, 'younger')
        flow.runner.launch('render', 1, SimpleNamespace())
        audio_offset_step.measure(flow, tmp_path / 'sound.wav', (30, 1))
        render, export = calls['specs']
        assert render.memory_watch is not None and export.memory_watch is None


def test_the_job_is_handed_back_with_its_cache(tmp_path, monkeypatch):
    """#803: released under its own reason; the unpacked project and its warm-up marks stay, Unreal stays on."""
    w = JobWorld(tmp_path, monkeypatch)
    w.flow_action = lambda job: (_ for _ in ()).throw(LocalConflict('main_memory_low', 'low'))
    result = w.run()
    assert result.released and not result.success and ('release', 'main_memory_low') in w.calls
    assert ('finish', False) in w.calls and not {'quarantine', 'disable'} & set(w.names())
