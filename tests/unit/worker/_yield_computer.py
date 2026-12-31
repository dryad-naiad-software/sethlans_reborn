# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A faked computer under the real ``YieldMonitor``: process list, ``nvidia-smi``, input time and settings.

Its poll pause is cut so that looks follow each other at once. A test file imports the fixtures
``computer`` and ``render`` as ``computer_fixture`` and ``render_fixture``.
"""
import collections
import dataclasses
import os
import subprocess
import threading
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent import config_idle, job_lifecycle, render_rules
from sethlans_worker_agent.idle_detection import contention, yield_monitor
from sethlans_worker_agent.render_rules import RenderRules

PACKAGE = 'sethlans_worker_agent.idle_detection'
WORKER = os.getpid()
DESKTOP = 9_000_000  # these PIDs are above any real one, so none is this process
BLENDER, OTHER_BLENDER = 9_000_001, 9_000_002  # the worker's two renders
PROGRAM = 9_000_003
DEADLINE = 5


class Computer:
    """Its processes ``{pid: (name, parent, start time)}``, the card's compute list and the looks at it."""

    def __init__(self):
        self.processes = {DESKTOP: ('explorer.exe', None, 0), WORKER: ('python.exe', DESKTOP, 1)}
        self.on_card = []
        self.nvidia_smi_works = True
        self.nvidia_smi_calls = 0
        self.window = {}
        self.rules = RenderRules(idle_seconds=900, art_programs=tuple(config_idle._DEFAULT_CREATIVE_APPS))
        self.last_input = 60.0  # seconds ago: somebody was here lately but is not typing
        self._looks = collections.Counter()  # per monitor thread
        self._looked = threading.Condition()
        self._starts = 1

    def start(self, pid, name, parent=DESKTOP):
        self._starts += 1
        self.processes = {**self.processes, pid: (name, parent, self._starts)}

    def nvidia_smi(self, _command, **_kwargs):
        self.nvidia_smi_calls += 1
        return SimpleNamespace(returncode=0 if self.nvidia_smi_works else 9,
                               stdout=''.join(f'{pid}\n' for pid in self.on_card))

    def rules_now(self):
        """Read once at the beginning of every look."""
        with self._looked:
            self._looks[threading.current_thread()] += 1
            self._looked.notify_all()
        return dataclasses.replace(self.rules, window=self.window)

    def save(self, **changes):
        """What a save on the worker page does."""
        self.rules = dataclasses.replace(self.rules, **changes)

    def let_look(self):
        """Returns when every monitor has made a whole look at the computer as it is now."""
        monitors = [thread for thread in threading.enumerate() if thread.name.startswith('yield-monitor-')]
        with self._looked:
            before = self._looks.copy()  # a look under way may have missed the change: the one after it has not
            assert monitors and self._looked.wait_for(
                lambda: all(self._looks[thread] >= before[thread] + 2 for thread in monitors), DEADLINE)


@pytest.fixture(name='computer')
def computer_fixture(mocker):
    computer = Computer()

    class Process:
        def __init__(self, pid=WORKER):
            if pid not in computer.processes:
                raise psutil.NoSuchProcess(pid)
            self.pid = pid
            self._name, self._parent, self._started = computer.processes[pid]

        def __eq__(self, other):
            return (self.pid, self._started) == (other.pid, other._started)

        def __hash__(self):
            return hash((self.pid, self._started))

        def name(self):
            return self._name

        def parents(self):
            above = Process(self._parent) if self._parent in computer.processes else None
            return [above, *above.parents()] if above else []

    mocker.patch.object(psutil, 'Process', Process)
    mocker.patch.object(psutil, 'pids', side_effect=lambda: list(computer.processes))
    mocker.patch.object(contention, 'subprocess', SimpleNamespace(
        run=computer.nvidia_smi, TimeoutExpired=subprocess.TimeoutExpired))
    computer.system = mocker.patch.object(contention, 'sys', SimpleNamespace(platform='linux'))
    mocker.patch.object(render_rules, 'current', side_effect=computer.rules_now)
    mocker.patch.object(yield_monitor, 'get_seconds_since_last_input', side_effect=lambda: computer.last_input)
    mocker.patch.object(yield_monitor, '_POLL_INTERVAL', 0.001)
    mocker.patch(f'{PACKAGE}._headless_result', False)
    return computer


@pytest.fixture(name='render')
def render_fixture(computer):
    """Starts one of the worker's renders under its monitor, as the job thread does."""
    monitors = []

    def begin(pid=BLENDER):
        computer.start(pid, 'blender', parent=WORKER)
        factory = job_lifecycle._make_yield_monitor_factory({'id': pid}, threading.Event(), threading.Event())
        monitors.append(factory(pid))
        return monitors[-1]

    yield begin
    for monitor in monitors:
        monitor.stop()


def reason_of(monitor):
    assert monitor.yield_event.wait(DEADLINE), 'the render was not stopped'
    return monitor.get_reason().reason
