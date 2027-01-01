# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher's whole loop when the data folder from setup is gone (#928).

The loop is the real one in the fake outside world of ``_crash_world.World``
(no process, a fake clock, no sleep); the fake manager or worker ends the way
the real one does, with exit 13 and its reason file. The loop's check for the
folder is the real one on its real thread; the world joins it after each pass,
so its answer is there at the next one.
"""
import threading

import pytest

from launcher import components, data_folder_wait, health_probe, machine_loop, supervision
from launcher import loop_decisions as ld
from shared import settings_file, start_failure
from shared.data_folder_presence import DataFolderMissingError
from shared.manager_exit_codes import EXIT_DATA_FOLDER
from tests.integration.launcher._crash_world import TICK

REASON = "The data folder D:\\data cannot be found."
WAITING = f"{REASON} {data_folder_wait.GOES_ON}"
PROGRAMS = pytest.mark.parametrize("mode, program", [("manager_worker", "manager"), ("worker", "worker")])


class Drive:
    """The data folder as the child and the launcher's check see it."""

    def __init__(self):
        self.there = False
        self.looks = []  # the component of each check
        self.blocked = None  # an event a check waits for, as on a dead network drive

    def require_present(self, component):
        self.looks.append(component)
        if self.blocked is not None:
            self.blocked.wait(10)
        if not self.there:
            raise DataFolderMissingError(REASON)


@pytest.fixture
def start(world, mocker, monkeypatch):
    """``start(mode, program, on_tick, waits_for)``: one loop run with a :class:`Drive`; the world and the drive."""
    drive = Drive()
    mocker.patch.object(data_folder_wait, "require_present", side_effect=drive.require_present)
    monkeypatch.setattr(data_folder_wait, "_check", None)

    def run(mode, program, on_tick, waits_for=start_failure.DATA_FOLDER):
        seen = world(mode)
        mocker.patch.object(health_probe, "wait_for_health", side_effect=lambda url, proc, **_: proc.poll() is None)

        def spawn(log):
            proc = seen._spawn(program, True)
            components.reason_path(log).unlink(missing_ok=True)
            if not drive.there:
                log.parent.mkdir(parents=True, exist_ok=True)
                with monkeypatch.context() as env:
                    env.setenv(start_failure.REASON_FILE_ENV, str(components.reason_path(log)))
                    start_failure.report(REASON, waits_for)
                proc.end(EXIT_DATA_FOLDER)
            return proc

        def tick(_world):
            check = data_folder_wait._check
            if check is not None and drive.blocked is None:
                check.join(10)
            on_tick(seen, drive)

        mocker.patch.object(components, f"start_{program}", side_effect=spawn)
        seen.on_tick = tick
        setup = mocker.Mock()
        machine_loop.run_loop(seen.ctx, setup=setup)
        setup.assert_not_called()
        return seen, drive

    return run


def _states(seen):
    return [entry for entry in seen.written if entry[0] != ld.STOPPING]


@PROGRAMS
def test_it_goes_on_by_itself_once_the_folder_is_there(start, caplog, mode, program):
    """#928: no start while the folder is missing, a look every 30 s, then one start with nobody's help;
    one log line when the wait begins and one when it goes on."""
    caplog.set_level("INFO")

    def on_tick(seen, drive):
        if seen.now >= 1000 + 100:
            drive.there = True
        elif len(seen.spawned[program]) != 1:
            raise AssertionError("a start while the folder was missing")
        if seen.now >= 1000 + 130:
            supervision.request_quit()

    seen, drive = start(mode, program, on_tick)

    assert _states(seen) == [(ld.STARTING, None), (ld.FAILED, WAITING), (ld.STARTING, None), (ld.RUNNING, None)]
    assert drive.looks == [program] * 4  # after 30, 60, 90 and 120 s
    first, second = seen.spawn_times[program]
    assert 120 <= second - first <= 120 + 2 * TICK
    assert [record.message for record in caplog.records if "data folder is" in record.message] == [
        "The data folder is missing; looking for it every 30 s", "The data folder is there; Sethlans goes on"]


@pytest.mark.parametrize("problem", [None, "Cannot parse sethlans.ini"], ids=["moved-away", "half-written"])
def test_a_settings_file_being_corrected_is_waited_for_too(start, mocker, problem):
    """#928: the folder is found while somebody corrects data_dir, so the file says nothing: no start and no
    setup then, and one start at the next look, once the file is whole again."""
    def on_tick(seen, drive):
        drive.there = True
        if seen.tick == 1:
            mocker.patch.object(settings_file, "setup_status", return_value=(None, problem))
        elif seen.now == 1000 + 45:
            assert len(drive.looks) == 1 and len(seen.spawned["manager"]) == 1
            mocker.patch.object(settings_file, "setup_status", return_value=("manager", None))
        elif seen.now >= 1000 + 70:
            supervision.request_quit()

    seen, drive = start("manager", "manager", on_tick)

    assert _states(seen) == [(ld.STARTING, None), (ld.FAILED, WAITING), (ld.STARTING, None), (ld.RUNNING, None)]
    assert len(drive.looks) == 2 and len(seen.spawned["manager"]) == 2


@pytest.mark.parametrize("request_, ends", [("restart", ld.RUNNING), ("reset", "setup"), ("quit", ld.FAILED)])
def test_a_check_that_hangs_holds_nothing_up(start, mocker, request_, ends):
    """#928: on a dead network drive the one check blocks; no second one starts, and Restart, Reset and Quit
    are carried out on the next pass."""
    asked = []
    mocker.patch.object(machine_loop.reset_setup, "reset_and_decide",
                        side_effect=lambda ctx: asked.append("setup") or ld.Decision(ld.FAILED, reason="reset"))

    def on_tick(seen, drive):
        if seen.tick == 1:
            drive.blocked = threading.Event()
        elif seen.tick == 300:  # 150 s: five looks would have been due
            assert len(drive.looks) == 1
            drive.there = request_ == "restart"
            seen.markers[300] = tuple("all" if name == request_ else None for name in ("quit", "reset", "restart")) + (None,)
        elif seen.tick == 302:
            supervision.request_quit()
        assert seen.tick <= (300 if request_ == "quit" else 302)

    seen, drive = start("manager", "manager", on_tick)
    drive.blocked.set()
    data_folder_wait._check.join(10)

    assert (asked or [_states(seen)[-1][0]]) == [ends]


def test_another_exit_13_is_not_waited_for(start):
    """#928: an unusable folder or settings file stays in FAILED until a person acts; nothing looks for it."""
    def on_tick(seen, drive):
        if seen.tick == 200:
            supervision.request_quit()

    seen, drive = start("manager", "manager", on_tick, waits_for=None)

    assert _states(seen) == [(ld.STARTING, None), (ld.FAILED, REASON)]
    assert drive.looks == [] and len(seen.spawned["manager"]) == 1
