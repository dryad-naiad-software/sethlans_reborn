# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render whose last start ended because the graphics card's memory was full tells the manager so in its error report
(``failure_kind="card_full"``, #788): the same machine may get the job again after a new memory test.
"""
import pytest

from sethlans_worker_agent.unreal_executor.outcomes import CardStopped, IsolationFailure, JobFailure, Refused, SurvivorsLeft
from tests.unit.worker.unreal._executor_fakes import phase_run
from tests.unit.worker.unreal._job_run_world import World, png_flow

FULL, GOOD = True, False


def _ends(tmp_path, monkeypatch, starts, error, kind='render'):
    """The result of a job whose starts filled the card or not, and that then ends with ``error``."""
    world = World(tmp_path, monkeypatch, kind=kind)

    def action(_job):
        for memory_ran_out in starts:
            run = phase_run('render')
            run.memory_ran_out = memory_ran_out
            world.runner.runs.append(run)
        raise error
    build = world.phase_runner
    monkeypatch.setattr(world, 'phase_runner', lambda *args: setattr(world, 'runner', build(*args)) or world.runner)
    world.flow_action = action
    return world.run()


@pytest.mark.parametrize('starts', [[FULL], [GOOD, FULL]], ids=['one-start', 'the-retry'])
def test_the_last_start_filled_the_card(tmp_path, monkeypatch, starts):
    """#788"""
    result = _ends(tmp_path, monkeypatch, starts, JobFailure('Unreal render failed.'))
    assert (result.failure_kind, result.error_message) == ('card_full', 'Unreal render failed.')


@pytest.mark.parametrize('starts, error, kind, sent', [
    ([], JobFailure('x'), 'render', 'machine'),
    ([GOOD], JobFailure('x'), 'render', 'machine'),
    ([FULL, GOOD], JobFailure('x'), 'render', 'machine'),
    ([FULL], JobFailure('x', 'project'), 'render', 'project'),
    ([FULL], Refused('x'), 'render', 'refused'),
    ([FULL], CardStopped('x'), 'render', 'machine'),
    ([FULL], IsolationFailure('x'), 'render', 'machine'),
    ([FULL], JobFailure('x'), 'pilot', 'machine'),
    ([FULL], SurvivorsLeft(((7, 'UnrealEditor'),)), 'render', 'machine'),
], ids=['no-start', 'not-full', 'only-an-earlier-start', 'project', 'refused', 'card-stopped', 'isolation', 'memory-test',
        'programs-left'])
def test_every_other_end_keeps_its_kind(tmp_path, monkeypatch, starts, error, kind, sent):
    """#788"""
    assert _ends(tmp_path, monkeypatch, starts, error, kind).failure_kind == sent


def test_a_failed_upload_after_a_good_render_stays_the_machines(tmp_path, monkeypatch):
    """#788"""
    world = World(tmp_path, monkeypatch)
    world.flow_action, world.upload_result = png_flow, False
    assert world.run().failure_kind == 'machine'
