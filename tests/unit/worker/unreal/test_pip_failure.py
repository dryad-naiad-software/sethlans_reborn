# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A job says so when Unreal could not install the Python packages that plugins of its project need (#801): a warning on a
finished job, one more sentence in the reason of a failed one. The log lines are invented, in the form Unreal writes.
"""
import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import pip_failure
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.runner_state import MonitorState
from tests.unit.worker.unreal._executor_fakes import outcome
from tests.unit.worker.unreal._job_run_world import World, png_flow
from tests.unit.worker.unreal._memory_report_fakes import FakeRunner
from tests.unit.worker.unreal.test_phases_and_recovery import runner

P = '[2026.01.01-10.00.00:000][  0]LogPython: '
RUN = P + 'Running python command: python '
VENV = RUN + '-m venv "/demo/Intermediate/PipInstall"'
CHECK = RUN + '-c "import pkg_resources;exit(0)"'
HELPERS = RUN + '-m pip install --upgrade --no-index --find-links "/engine/wheels" helpers==1.0'
READ = RUN + '-m ue_parse_plugin_reqs  -vv "/demo/in.txt" "/demo/out.txt"'
INSTALL = RUN + '-m pip install --disable-pip-version-check --only-binary=:all: -r "/demo/out.txt"'
NO_PACKAGE = P + 'ERROR: No matching distribution found for demo==1.0'
NO_ENVIRONMENT = P + 'Error: Unable to create pip install environment (1)'
NO_PROCESS = P + 'Error: Unable to create python process'

OFFLINE = [VENV, CHECK, HELPERS, READ, INSTALL, NO_PACKAGE]
INSTALLED_NOW = [VENV, CHECK, HELPERS, READ, INSTALL, READ]


def start(lines, reason='exited'):
    """One start of Unreal whose log held ``lines``, counted by the rules a real start is given."""
    spec = runner()[0]._spec(SimpleNamespace(env={}), 'prep', 1, None, None, False, None, None)
    state = MonitorState(spec, 0.0)
    state.waiter = threading.Event()
    assert state.lines(lines, 1.0) is None  # none of the lines ends the start
    return SimpleNamespace(phase='prep', outcome=replace(outcome(reason=reason), rule_counts=state.scan.counts),
                           card_watch=None, pre=None, post=None)


@pytest.mark.parametrize('lines,failed', [
    (OFFLINE, True),
    ([VENV, NO_ENVIRONMENT], True),
    ([VENV, CHECK, HELPERS], True),
    ([VENV, CHECK, HELPERS, READ, NO_PROCESS], True),
    (INSTALLED_NOW, False),
    ([*INSTALLED_NOW[:5], NO_PACKAGE, READ], False),
    ([CHECK, READ], False),
    ([P + 'Using Python 3.11'], False),
], ids=['offline', 'no-environment', 'no-helpers', 'no-process', 'installed-now', 'pip-complained-but-installed',
        'installed-before', 'no-such-plugin'])
def test_a_start_without_the_packages_is_recognised(lines, failed):
    """#801: Unreal itself never says that the install failed; the steps it logged show it."""
    assert pip_failure.failed(start(lines)) is failed


def test_a_start_that_was_stopped_from_outside_says_nothing():
    """#801: a cancel in the middle of the install is no failed install."""
    assert pip_failure.failed(start(OFFLINE, reason='cancelled')) is False


class PipWorld(World):
    """A job whose starts of Unreal held these log lines."""
    starts = ()

    def phase_runner(self, config, registry, job, cancel, shutdown, sampler):
        return FakeRunner(config=config, runs=[start(lines) for lines in self.starts], profile_reset=0, user_cvars=0,
                          collisions=[], zen_ok=True)


def run_job(tmp_path, monkeypatch, starts, action=png_flow):
    world = PipWorld(tmp_path, monkeypatch)
    world.starts, world.flow_action = starts, action
    return world.run()


def failing(job):
    raise JobFailure('The render made no picture.')


def test_a_finished_job_carries_the_warning_once(tmp_path, monkeypatch):
    """#801: the job is done and uploaded; its output names the packages, once for all its starts."""
    result = run_job(tmp_path, monkeypatch, [OFFLINE, OFFLINE])
    assert result.success and result.stdout.count(f'warning={pip_failure.WARNING}') == 1


@pytest.mark.parametrize('starts,named', [
    ([OFFLINE, OFFLINE], True),
    ([OFFLINE, INSTALLED_NOW], False),
], ids=['last-start-without-them', 'installed-by-the-last-start'])
def test_a_failed_job_names_the_packages_after_its_own_reason(tmp_path, monkeypatch, starts, named):
    """#801: the reason stays first; the packages are named only when the start that failed lacked them."""
    result = run_job(tmp_path, monkeypatch, starts, failing)
    assert not result.success and result.error_message.startswith('The render made no picture.')
    assert (pip_failure.WARNING in result.error_message) is named
