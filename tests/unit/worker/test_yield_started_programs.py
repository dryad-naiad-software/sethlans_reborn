# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#705: only a person's use of the computer stops a render."""
import pytest

from sethlans_worker_agent.idle_detection import session_win32, yield_monitor
from tests.unit.worker._yield_computer import (  # noqa: F401 - the fixtures
    BLENDER, DESKTOP, OTHER_BLENDER, PACKAGE, PROGRAM, WORKER, computer_fixture, reason_of, render_fixture)


@pytest.mark.parametrize('name', ['blender-3.6', 'Nuke15.1.exe', 'houdinifx.exe', 'Adobe Premiere Pro.exe', 'Cinema 4D.exe',
                                  'After Effects'])
def test_an_art_program_started_during_the_render_stops_it(computer, render, name):
    """#705: "Cinema 4D.exe" was not matched by cinema4d; the generous matches stay."""
    monitor = render()
    computer.start(PROGRAM, name)
    assert reason_of(monitor) == 'artist_return_app_launch'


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
    assert reason_of(monitor) == 'artist_return_app_launch'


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
    assert [reason_of(monitor) for monitor in monitors] == [reason, reason]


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
    assert reason_of(monitor) == reason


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
    assert reason_of(monitor) == 'artist_return_gpu_contention'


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
    computer.save(slow_path_seconds=0)
    computer.last_input = 0.0
    monitor = render()
    computer.start(PROGRAM, 'maya.exe')
    computer.on_card = [PROGRAM]
    session_win32._note_unlock()
    computer.let_look()
    assert not monitor.yield_event.is_set()

    mocker.patch.object(yield_monitor, 'is_inside_claim_window', return_value=False)
    monitor._render_start_time -= 60  # past the pause for a job taken in the last minute
    assert reason_of(monitor) == 'schedule_window_closed'


def test_an_error_in_one_look_does_not_end_the_monitor(computer, render, mocker, caplog):
    """#897: its thread ended without a word, and nothing stopped that render any more."""
    monitor = render()
    input_time = mocker.patch.object(yield_monitor, 'get_seconds_since_last_input', side_effect=RuntimeError('boom'))
    computer.let_look()
    input_time.side_effect = lambda: computer.last_input
    computer.start(PROGRAM, 'maya.bin')
    assert reason_of(monitor) == 'artist_return_app_launch'
    assert [record.levelname for record in caplog.records if 'boom' in record.getMessage()].count('ERROR') == 1
