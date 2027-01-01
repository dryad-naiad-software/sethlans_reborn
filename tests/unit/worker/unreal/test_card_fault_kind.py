# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A job whose graphics card stopped answering tells the manager so (``failure_kind="card_fault"``, #785), but only when
it made this worker refuse the project: the manager holds the version when two machines say it.
"""
import pytest

from sethlans_worker_agent.unreal_executor import refused_projects
from sethlans_worker_agent.unreal_executor.outcomes import CardStopped, JobFailure, LocalConflict, SurvivorsLeft
from tests.unit.worker.unreal._executor_fakes import phase_run
from tests.unit.worker.unreal._job_run_world import World

HANG, FAULT = refused_projects.CARD_HANG, refused_projects.CARD_FAULT
LEFT = ((7, 'UnrealEditor'),)


@pytest.fixture(autouse=True)
def nothing_refused():
    refused_projects.reset_for_tests()
    yield
    refused_projects.reset_for_tests()


def _ends(tmp_path, monkeypatch, error, *, refuses=HANG, faulted=True, kind='render', survivors=()):
    """The result of a job whose start lost its card or not (``faulted``), and that then ends with ``error``."""
    world = World(tmp_path, monkeypatch, kind=kind)
    world.survivors = survivors
    build = world.phase_runner
    monkeypatch.setattr(world, 'phase_runner', lambda *args: setattr(world, 'runner', build(*args)) or world.runner)

    def action(_job):
        run = phase_run('render')
        run.outcome.card_report = 'Xid 109' if faulted else ''
        world.runner.runs.append(run)
        if refuses:
            refused_projects.refuse(refuses, world.runner.project, 5)
        raise error
    world.flow_action = action
    return world.run()


@pytest.mark.parametrize('error, values', [
    (CardStopped('x'), {}),
    (JobFailure('x'), {'refuses': FAULT}),
    (CardStopped('x'), {'kind': 'pilot'}),
    (SurvivorsLeft(LEFT), {}),
    (CardStopped('x'), {'survivors': LEFT}),
], ids=['hang', 'third-fault-in-a-row', 'memory-test', 'programs-left', 'programs-left-at-the-end'])
def test_the_project_is_refused_for_the_card(tmp_path, monkeypatch, error, values):
    """#785"""
    assert _ends(tmp_path, monkeypatch, error, **values).failure_kind == 'card_fault'


@pytest.mark.parametrize('error, values, sent', [
    (JobFailure('x'), {'refuses': None}, 'machine'),
    (JobFailure('x'), {'faulted': False}, 'machine'),
    (JobFailure('x'), {'refuses': refused_projects.ADAPTER}, 'machine'),
    (JobFailure('x', 'project'), {}, 'project'),
], ids=['a-single-fault', 'no-fault-in-this-job', 'refused-for-something-else', 'the-projects-own-failure'])
def test_every_other_failure_keeps_its_kind(tmp_path, monkeypatch, error, values, sent):
    """#785"""
    assert _ends(tmp_path, monkeypatch, error, **values).failure_kind == sent


def test_a_job_handed_back_is_no_failure(tmp_path, monkeypatch):
    """#785: the manager reads the kind only from a failed job."""
    result = _ends(tmp_path, monkeypatch, LocalConflict('hang', 'x'))
    assert result.failure_kind != 'card_fault'
