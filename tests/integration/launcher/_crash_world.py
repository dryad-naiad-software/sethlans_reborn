# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The fake outside world for the launcher loop tests (FR-CR-2 to FR-CR-8): :class:`World` (its fixtures are in ``conftest.py``).

``machine_loop.run_loop`` runs with the real ``starting``, ``running``, ``running_children`` and ``failed``;
only what lies outside the launcher is replaced: the two child programs (a :class:`FakeProc` each, spawned
on request; a live manager holds its listener), the health probe, Caddy, the tray's markers and the state file the tray reads.
Time is a
number the loop's own wait advances by half a second per pass, so a run of minutes takes milliseconds
and nothing sleeps. A script runs at the end of each pass (``World.on_tick``) and plays the part of the
outside world: a child crashing, a tray click.
"""
from __future__ import annotations

import threading

from launcher import caddy_wiring, components, health_probe, machine_loop, setup_state, supervision, waitress_ready
from launcher.loop_context import LoopContext
from launcher import tray_ipc
from shared import port_wait, settings_file
from tests.unit.launcher._loop_fakes import FakeProc, make_ctx

START = 1000.0
TICK = 0.5


class World:
    """The fake outside world of one loop run (module doc)."""

    def __init__(self, mocker, tmp_path, mode):
        self.mode = mode
        self.now = START
        self.tick = 0
        self.spawned = {"manager": [], "worker": []}
        self.spawn_times = {"manager": [], "worker": []}
        self.written = []  # (state, reason) for the tray, in order
        self.markers = {}  # tick -> (quit, reset, restart, restart_worker) read on that pass
        self.real_markers = False  # read the tray's marker files too
        self.on_tick = lambda world: None
        self.worker_obeys = True
        self.setup_calls = []
        self.stop_caddy = mocker.patch.object(caddy_wiring, "stop_caddy")
        self.stop_caddy.side_effect = lambda timeout=5.0: supervision.take_caddy_supervisor()
        self.start_caddy = mocker.patch.object(caddy_wiring, "start_or_retarget", side_effect=self._start_caddy)
        mocker.patch.object(caddy_wiring, "configured_public_port", return_value=8080)
        mocker.patch.object(caddy_wiring, "loopback_ports", return_value=(1, 8090, 8088))
        mocker.patch.object(waitress_ready, "listener_is_ours", side_effect=self._listening)
        mocker.patch.object(port_wait, "is_free_on_loopback", return_value=True)
        mocker.patch.object(health_probe, "probe_health_once", return_value=True)
        mocker.patch.object(health_probe, "wait_for_health", return_value=True)
        mocker.patch.object(settings_file, "setup_finished", return_value=mode)
        mocker.patch.object(setup_state, "write_launcher_state",
                            side_effect=lambda state, port=None, reason=None: self.written.append((state, reason)))
        mocker.patch.object(setup_state, "delete_token")
        mocker.patch.object(setup_state, "clear_last_failure")
        mocker.patch.object(components, "start_manager", side_effect=lambda log: self._spawn("manager", True))
        mocker.patch.object(components, "start_worker", side_effect=lambda log: self._spawn("worker", self.worker_obeys))
        mocker.patch.object(supervision, "wait_or_quit", side_effect=self._wait)
        mocker.patch.object(LoopContext, "consume_markers", lambda ctx: self._markers(ctx))
        self.ctx = make_ctx(tmp_path, clock=lambda: self.now, no_browser=True)

    def _start_caddy(self, port, **_kwargs):
        """Caddy started: a fake supervisor is registered, as the real one is."""
        supervision.set_caddy_supervisor(type("Supervisor", (), {"error_event": threading.Event()})())

    def _listening(self, pid, port=None):
        """A child's own listener (#420, #610): a spawned manager or worker that still lives holds it."""
        procs = self.spawned["manager"] + self.spawned["worker"]
        return any(proc.pid == pid and proc.poll() is None for proc in procs)

    def _markers(self, ctx):
        if self.tick in self.markers:
            return self.markers.pop(self.tick)
        if self.real_markers:
            return tray_ipc.consume_all_markers(ctx.settings_dir, ctx.secret, ctx.tray_pid, ctx.markers_since)
        return (None, None, None, None)

    def _spawn(self, name, obeys):
        proc = FakeProc(pid=100 * len(self.spawned["worker"] + self.spawned["manager"]) + 1, obeys=obeys)
        self.spawned[name].append(proc)
        self.spawn_times[name].append(self.now)
        return proc

    def _wait(self, timeout):
        self.now += timeout
        self.tick += 1
        self.on_tick(self)
        return supervision.quit_requested()

    def states(self):
        return [state for state, _ in self.written]

    def reasons(self, state):
        return [reason for s, reason in self.written if s == state]

    def quit(self):
        supervision.request_quit(supervision.QUIT_ALL)

    def setup(self, ctx, decision):
        """The SETUP step: record what the loop hands over, then end the run."""
        self.setup_calls.append((self.tick, ctx.manager, ctx.worker, decision))
        self.quit()
        return decision

    def run(self) -> int:
        return machine_loop.run_loop(self.ctx, self.setup)
