# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #625: a dead, unreaped root answers for a tree of its own only, so the earlier snapshot counts too."""
from types import SimpleNamespace

from sethlans_worker_agent.unreal_executor import process_runner, process_tree

from ._process_runner_world import World
from ._runner_fakes import FakeProcess, FakePs


def _tree(tmp_path):
    """A root and a child that survives ``kill()``."""
    kid = FakePs(1004, exe='/ue/ShaderCompileWorker')
    world = World(tmp_path, kids=[kid])
    world.root.kids = [kid]
    kid.kill = lambda: None
    return world, kid


def _zombie(root):
    """Dead but not reaped: still found and still "running", its children have another parent."""
    root.kids = []
    root.is_running = lambda: True


def test_a_child_that_survives_the_stop_is_reported_once_the_root_is_a_zombie(tmp_path):
    """#625: ``_confirm`` replaced the stop's full snapshot with ``[root]``."""
    world, kid = _tree(tmp_path)
    world.root.kill = lambda: (setattr(world.root, 'alive', False), _zombie(world.root))
    outcome = world.run(world.spec(timeout_s=10), windows=False, exit_wait_s=0)
    assert outcome.reason == 'timeout' and [pid for pid, _exe in outcome.survivors] == [kid.pid]


def test_a_stop_that_finds_the_root_already_dead_keeps_the_earlier_tree(tmp_path):
    """#625: the stop's own ``[root]`` snapshot overwrote the one the monitor had taken."""
    world, kid = _tree(tmp_path)
    runner = process_runner.ProcessRunner(world.spec(), windows=False, process_factory=lambda pid: world.procs[pid],
                                          process_iter=lambda: [], exit_wait_s=0)
    runner.proc = FakeProcess(world.root)
    runner._snapshot = [world.root, kid]
    world.root.alive = False
    _zombie(world.root)
    runner._terminate()
    assert [pid for pid, _exe in runner.confirm_exit()] == [kid.pid]


def test_a_late_child_of_the_current_holder_of_a_reused_pid_is_still_found(tmp_path):
    """#625: merged snapshots can hold a PID twice; the running entry is the one that can be a parent."""
    current, earlier, late = FakePs(7), FakePs(7), FakePs(8)
    earlier.alive = False
    current.kill = lambda: None
    late.ppid = lambda: 7
    process_tree.confirm_fallback_exit([current, earlier], frozenset(), timeout_s=0, process_iter=lambda: [late])
    assert late.killed


def test_a_stranger_on_the_reaped_roots_pid_is_left_alone(tmp_path):
    """#625: once the root is reaped its PID can be another process's, so it is not looked up again."""
    world = World(tmp_path)
    stranger = FakePs(world.root.pid)
    runner = process_runner.ProcessRunner(world.spec(), windows=False, process_factory=lambda pid: stranger,
                                          process_iter=lambda: [], exit_wait_s=0)
    runner.proc = SimpleNamespace(pid=stranger.pid, poll=lambda: 0, wait=lambda timeout=None: 0)
    assert runner.confirm_exit() == () and not stranger.killed
