# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#886: the settings for when to render may change while a render runs."""
from sethlans_worker_agent.idle_detection import session_win32, yield_monitor
from tests.unit.worker._yield_computer import PROGRAM, computer_fixture, reason_of, render_fixture  # noqa: F401 - the fixtures


def test_turning_idle_detection_on_during_a_render_counts_only_what_happens_from_then_on(computer, render):
    """#886: the render went on beside a person; the save itself must not stop it, a program started later does."""
    computer.save(idle_enabled=False)
    computer.last_input = 0.0
    monitor = render()
    computer.start(PROGRAM, 'maya.bin')
    computer.on_card = [PROGRAM]
    session_win32._note_unlock()
    computer.let_look()
    computer.save(idle_enabled=True)
    computer.let_look()
    assert not monitor.yield_event.is_set()
    computer.start(PROGRAM + 1, 'maya.bin')
    assert reason_of(monitor) == 'artist_return_app_launch'


def test_with_idle_detection_off_a_render_goes_on_when_the_hours_end_until_it_is_turned_on(computer, render, mocker):
    """#886: as before, although the render is watched now."""
    mocker.patch.object(yield_monitor, 'is_inside_claim_window', return_value=False)
    computer.save(idle_enabled=False)
    monitor = render()
    monitor._render_start_time -= 60
    computer.let_look()
    assert not monitor.yield_event.is_set()
    computer.save(idle_enabled=True)
    assert reason_of(monitor) == 'schedule_window_closed'


def test_a_longer_time_without_input_does_not_bring_back_a_program_that_did_not_count(computer, render):
    """#886: it had started by itself while nobody was there by the old limit."""
    computer.last_input = 1000.0
    monitor = render()
    computer.start(PROGRAM, 'maya.bin')
    computer.let_look()
    computer.save(idle_seconds=1800)
    computer.let_look()
    assert not monitor.yield_event.is_set()
