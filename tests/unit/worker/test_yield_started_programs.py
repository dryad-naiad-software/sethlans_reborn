# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#705: only a person's use of the computer stops a render.

The real ``YieldMonitor`` runs on a faked process list, ``nvidia-smi`` and
input time; its poll pause is cut so that looks follow each other at once.
"""
import collections
import os
import subprocess
import threading
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent import config, job_lifecycle
from sethlans_worker_agent.idle_detection import contention, session_win32, yield_monitor

PACKAGE = 'sethlans_worker_agent.idle_detection'
WORKER = os.getpid()
DESKTOP = 9_000_000  # these PIDs are above any real one, so none is this process
BLENDER, OTHER_BLENDER = 9_000_001, 9_000_002  # the worker's two renders
PROGRAM = 9_000_003
DEADLINE = 5


class _Computer:
    """Its processes ``{pid: (name, parent, start time)}``, the card's compute list and the looks at it."""

    def __init__(self):
        self.processes = {DESKTOP: ('explorer.exe', None, 0), WORKER: ('python.exe', DESKTOP, 1)}
        self.on_card = []
        self.nvidia_smi_works = True
        self.nvidia_smi_calls = 0
        self.window = {}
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

    def schedule(self):
        """Read once at the beginning of every look."""
        with self._looked:
            self._looks[threading.current_thread()] += 1
            self._looked.notify_all()
        return self.window

    def let_look(self):
        """Returns when every monitor has made a whole look at the computer as it is now."""
        monitors = [thread for thread in threading.enumerate() if thread.name.startswith('yield-monitor-')]
        with self._looked:
            before = self._looks.copy()  # a look under way may have missed the change: the one after it has not
            assert monitors and self._looked.wait_for(
                lambda: all(self._looks[thread] >= before[thread] + 2 for thread in monitors), DEADLINE)


@pytest.fixture
def computer(mocker):
    computer = _Computer()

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
    mocker.patch.object(config, 'get_schedule_config', side_effect=computer.schedule)
    mocker.patch.object(yield_monitor, 'get_seconds_since_last_input', side_effect=lambda: computer.last_input)
    mocker.patch.object(config, 'IDLE_THRESHOLD_SECONDS', 900)
    mocker.patch.object(yield_monitor, '_POLL_INTERVAL', 0.001)
    mocker.patch(f'{PACKAGE}._headless_result', False)
    return computer


@pytest.fixture
def render(computer):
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


def _reason(monitor):
    assert monitor.yield_event.wait(DEADLINE), 'the render was not stopped'
    return monitor.get_reason().reason


@pytest.mark.parametrize('name', ['blender-3.6', 'Nuke15.1.exe', 'houdinifx.exe', 'Adobe Premiere Pro.exe', 'Cinema 4D.exe',
                                  'After Effects'])
def test_an_art_program_started_during_the_render_stops_it(computer, render, name):
    """#705: "Cinema 4D.exe" was not matched by cinema4d; the generous matches stay."""
    monitor = render()
    computer.start(PROGRAM, name)
    assert _reason(monitor) == 'artist_return_app_launch'


@pytest.mark.parametrize('name', ['systemd-resolved', 'systemd-resolve', 'resolvectl'])
def test_a_system_service_is_no_art_program(computer, render, name):
    """#705: "resolve" matched the Linux name service, whole and as the kernel cuts it."""
    monitor = render()
    computer.start(PROGRAM, name)
    computer.let_look()
    assert not monitor.yield_event.is_set()


def test_a_program_open_before_the_render_does_not_count_but_its_reused_pid_does(computer, render):
    """#705: a Blender window left open stopped every render."""
    computer.start(PROGRAM, 'blender.exe')
    monitor = render()
    computer.let_look()
    assert not monitor.yield_event.is_set()
    computer.start(PROGRAM, 'blender.exe')  # the window was closed and its PID given to a new one
    assert _reason(monitor) == 'artist_return_app_launch'


def test_two_renders_do_not_stop_each_other(computer, render):
    """#705: each took the other's Blender, on the card and in the process list, for a person's."""
    first = render(BLENDER)
    computer.on_card = [BLENDER]
    computer.let_look()
    second = render(OTHER_BLENDER)
    computer.start(PROGRAM, 'blender', parent=OTHER_BLENDER)  # and what a render starts itself
    computer.on_card = [BLENDER, OTHER_BLENDER, PROGRAM]
    computer.let_look()
    assert not first.yield_event.is_set() and not second.yield_event.is_set()


@pytest.mark.parametrize('happens, reason', [
    (lambda computer: computer.start(PROGRAM, 'maya.bin'), 'artist_return_app_launch'),
    (lambda computer: session_win32._note_unlock(), 'artist_return_session_unlock'),
])
def test_a_person_stops_both_renders(computer, render, happens, reason):
    """#705: the first render to see an unlock used it up, and the other went on."""
    monitors = [render(BLENDER), render(OTHER_BLENDER)]
    happens(computer)
    assert [_reason(monitor) for monitor in monitors] == [reason, reason]


@pytest.mark.parametrize('nobody', [900.0, None])
@pytest.mark.parametrize('program, on_card, reason', [
    ('maya.bin', [], 'artist_return_app_launch'),
    ('ollama', [PROGRAM], 'artist_return_gpu_contention'),
])
def test_a_program_that_starts_by_itself_stops_nothing(computer, render, nobody, program, on_card, reason):
    """#705: the claim gate says "free" then (or cannot tell), so the job would be claimed and stopped for ever."""
    computer.last_input = nobody
    monitor = render()
    computer.let_look()
    computer.start(PROGRAM, program)
    computer.on_card = on_card
    computer.let_look()
    assert not monitor.yield_event.is_set()
    computer.last_input = 899.0  # the gate holds the worker from here on
    assert _reason(monitor) == reason


def test_an_unlock_before_the_render_does_not_stop_it(computer, render):
    """#705: an unlock hours ago stopped the next render at once."""
    session_win32._note_unlock()
    monitor = render()
    computer.let_look()
    assert not monitor.yield_event.is_set()


def test_on_linux_only_a_program_new_on_the_card_stops_the_render(computer, render):
    """#705: one that computes since before the render says nothing about a person coming back."""
    computer.start(PROGRAM, 'trainer')
    computer.on_card = [PROGRAM]
    monitor = render()
    computer.let_look()
    assert not monitor.yield_event.is_set()
    computer.start(PROGRAM + 1, 'trainer')
    computer.on_card = [PROGRAM, BLENDER, PROGRAM + 1]
    assert _reason(monitor) == 'artist_return_gpu_contention'


def test_a_card_list_that_could_not_be_read_is_not_an_empty_one(computer, render):
    """#705: else every program on the card would look new at the next look."""
    computer.start(PROGRAM, 'trainer')
    computer.on_card = [PROGRAM]
    computer.nvidia_smi_works = False
    monitor = render()
    computer.let_look()
    computer.nvidia_smi_works = True
    computer.let_look()
    assert not monitor.yield_event.is_set()


def test_on_windows_the_card_list_is_not_used(computer, render):
    """#705: there it holds every desktop program."""
    computer.system.platform = 'win32'
    monitor = render()
    computer.on_card = [DESKTOP]
    computer.let_look()
    assert not monitor.yield_event.is_set() and computer.nvidia_smi_calls == 0


@pytest.mark.parametrize('case', ['no desktop', 'the window overrides idle detection'])
def test_where_nobody_is_waited_for_only_the_end_of_the_hours_stops_a_render(computer, render, mocker, case):
    """#705: the claim gate does not ask for a person there, so the job would go round for ever."""
    if case == 'no desktop':
        mocker.patch(f'{PACKAGE}._headless_result', True)
    else:
        computer.window = {'enabled': True, 'overrides_idle_detection': True}
        mocker.patch.object(yield_monitor, 'is_inside_claim_window', return_value=True)
        mocker.patch(f'{PACKAGE}.schedule.is_inside_claim_window', return_value=True)
    mocker.patch('sethlans_worker_agent.config.IDLE_SLOW_PATH_THRESHOLD_SECONDS', 0)
    computer.last_input = 0.0
    monitor = render()
    computer.start(PROGRAM, 'maya.exe')
    computer.on_card = [PROGRAM]
    session_win32._note_unlock()
    computer.let_look()
    assert not monitor.yield_event.is_set()

    mocker.patch.object(yield_monitor, 'is_inside_claim_window', return_value=False)
    monitor._render_start_time -= 60  # past the pause for a job taken in the last minute
    assert _reason(monitor) == 'schedule_window_closed'
