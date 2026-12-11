# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The post-tick callback of one child action (UP-SND-2, UP-UI-5, UP-UI-6)."""
import time

import unreal

from ..core.child_proc import deadline, is_running, poll

PROGRESS_STEPS = 20  # a log line every 5 % while zipping
NO_CHILD_TEXT = "The background process is not running."


class Driver:
    """Owns the callback for one child action.  ``on_status(status)`` gets each new status before the last,
    ``on_done(status)`` the last one, after the callback is unregistered (so a modal may open there)."""

    def __init__(self, on_status, on_done):
        self._on_status, self._on_done = on_status, on_done
        self._handle = None
        self._stage = None
        self._step = -1
        self._logged_errors = set()
        self._in_step = False
        self._finished = False

    def begin(self):
        """Register the callback; a driver serves one action."""
        if self._handle is not None or self._finished:
            raise RuntimeError("the driver is already registered or finished")
        self._handle = unreal.register_slate_post_tick_callback(self._tick)

    def _tick(self, delta_seconds):
        self.step(time.monotonic())

    def _unregister(self):
        handle, self._handle = self._handle, None
        if handle is not None:
            unreal.unregister_slate_post_tick_callback(handle)

    def _error(self, what, exc):
        text = f"{what}: {type(exc).__name__}: {exc}"
        if text not in self._logged_errors:  # one line per distinct text, never one per frame
            self._logged_errors.add(text)
            unreal.log_error(f"Sethlans: {text}")

    def _guard(self, what, func, *args):
        try:
            return func(*args)
        except Exception as exc:  # a bug here must not stop the driver
            self._error(what, exc)
            return None

    def _log(self, status):
        """One line when the stage changes, and while zipping each time the progress passes a 5 % step."""
        total, text = status.get('total_bytes', 0), status.get('text', "")
        step = status.get('done_bytes', 0) * PROGRESS_STEPS // total if status.get('stage') == 'zipping' and total else -1
        changed = status.get('stage') != self._stage
        if text and (changed or step > self._step):
            unreal.log(f"Sethlans: {text}")
        self._stage, self._step = status.get('stage'), step

    def _finish(self, status):
        """The last status: logged, the callback unregistered, then ``on_done`` (each step guarded, so ``on_done``
        always runs, once)."""
        self._finished = True
        self._guard("log", self._log, status)
        try:
            self._unregister()
        except Exception as exc:  # the handle is already cleared: it is not unregistered twice
            self._error("unregister", exc)
        self._guard("done callback", self._on_done, status)

    def step(self, now):
        """One tick's work (the commandlet tests call this, since post-tick callbacks do not run there).  A call
        from inside ``on_status`` or ``on_done`` (a modal pumps Slate) returns at once."""
        if self._in_step or self._finished:
            return
        self._in_step = True
        try:
            self._work(now)
        finally:
            self._in_step = False

    def _work(self, now):
        self._guard("deadline", deadline, now)
        status = self._guard("poll", poll, now)
        if status is None:
            if is_running():
                return
            status = no_child_status()
        elif is_running():
            self._guard("log", self._log, status)
            self._guard("status callback", self._on_status, status)
            return
        self._finish(status)


def no_child_status():
    """The final status of a driver whose child is gone (the shape ``child_proc`` makes up for a dead child)."""
    return {'seq': 0, 'state': "failed", 'stage': "", 'text': "", 'done_bytes': 0, 'total_bytes': 0, 'findings': [],
            'result': None, 'error': NO_CHILD_TEXT, 'partial_path': "", 'committing': False}
