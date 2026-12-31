# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#705: the load of the worker's own renders does not make the computer "In use" (real ``hold`` and ``is_idle``)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import hold, idle_detection, job_lifecycle, own_load, render_rules
from sethlans_worker_agent.benchmark import runner
from sethlans_worker_agent.idle_detection import contention
from sethlans_worker_agent.render_rules import RenderRules

VERDICT = hold.verdict  # the autouse isolation fixture replaces it in each test


class _Computer:
    """A clock, the last input and the load; ``cpu_percent`` covers the time since its last call, as psutil's does."""

    def __init__(self):
        self.now, self.last_input = 100_000.0, 0.0
        self.card, self.cpu = 0, 0  # percent
        self._cpu = []  # (seconds, percent) since the last call

    def wait(self, seconds):
        self._cpu.append((seconds, self.cpu))
        self.now += seconds

    def cpu_percent(self, interval=None):
        spans, self._cpu = self._cpu, []
        return sum(s * percent for s, percent in spans) / (sum(s for s, _percent in spans) or 1)

    def passes(self, count=4, every=10):
        """The hold of ``count`` loop passes."""
        holds = []
        for _ in range(count):
            self.wait(every)
            holds.append(VERDICT())
        return holds


@pytest.fixture
def computer(mocker):
    computer = _Computer()
    own_load.reset_for_tests()
    contention._cpu_samples.clear()
    mocker.patch.object(own_load, 'time', SimpleNamespace(monotonic=lambda: computer.now))
    mocker.patch.object(contention.psutil, 'cpu_percent', side_effect=computer.cpu_percent)
    mocker.patch.object(contention.subprocess, 'run', side_effect=lambda *_a, **_k: SimpleNamespace(
        returncode=0, stdout=f'{computer.card}\n'))
    mocker.patch.object(contention, 'sys', SimpleNamespace(platform='win32'))
    mocker.patch.object(idle_detection, 'get_seconds_since_last_input',
                        side_effect=lambda: computer.now - computer.last_input)
    mocker.patch.object(idle_detection, '_headless_result', False)
    mocker.patch.object(idle_detection, '_cooldown_until', 0.0)
    mocker.patch.object(render_rules, 'current', return_value=RenderRules())
    yield computer
    own_load.reset_for_tests()
    contention._cpu_samples.clear()


def _run_job(mocker, during):
    mocker.patch.object(job_lifecycle, '_process_claimed_job_inner', side_effect=lambda _job: during())
    mocker.patch.object(job_lifecycle.job_resources, 'release_after_job')
    job_lifecycle.process_claimed_job({'id': 705})


def _run_benchmark(mocker, during):
    mocker.patch.object(runner, 'measure', side_effect=lambda _run: during() or runner.Measurement(cut_short=True))
    runner._thread_main(mocker.Mock(device={'device_key': 'cpu', 'identity': '', 'settings_sig': ''}), lambda: None)


@pytest.mark.parametrize('run', [_run_job, _run_benchmark])
def test_the_workers_own_load_is_not_a_person(computer, mocker, run):
    """#705: it took no second job during its own render, and its samples counted on after the end."""
    holds = []

    def render():
        computer.card = computer.cpu = 100
        holds.extend(computer.passes())

    computer.cpu = 60  # what else runs, below the limit of 70 by itself
    holds += computer.passes()
    run(mocker, render)
    computer.cpu = 60
    holds.append(VERDICT())  # just ended: nvidia-smi still shows the render
    computer.card = 0
    holds += computer.passes()
    assert holds == [None] * 13


def test_short_renders_between_two_passes_leave_no_samples_behind(computer, mocker):
    """#705: a render that begins and ends between two passes must not add up to "In use" either."""
    def render():
        computer.cpu = 100
        computer.wait(8)
        computer.cpu = 0

    holds = []
    for _ in range(5):
        _run_job(mocker, render)
        computer.wait(2)
        holds.append(VERDICT())
    assert holds + computer.passes() == [None] * 9


def test_a_person_at_the_computer_still_holds_it_during_a_render(computer, mocker):
    """#705: only the load is left out while a render runs, never the input."""
    holds = []

    def render():
        computer.last_input = computer.now
        holds.extend(computer.passes(1))

    _run_job(mocker, render)
    assert holds == [hold.IN_USE]


def test_the_load_of_another_program_still_holds_the_worker(computer):
    """#705: with no render of its own, a busy card is somebody else's."""
    computer.card = 100
    assert computer.passes(1) == [hold.IN_USE]
