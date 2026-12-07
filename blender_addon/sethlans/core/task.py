# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one background task and its messages (BA-UP-1).

At most one task runs at a time (``TaskSlot``).  It runs in a daemon thread
and talks to the main thread only through a ``queue.SimpleQueue`` of tuples:

- ``("stage", text)`` (a step's percent in its text at most every 0.2 s,
  ``stage_percent``), ``("progress", done, total)`` (at most every 0.2 s,
  and always the last one), ``("findings", [Finding, ...])``,
  ``("projects", [project, ...])``, ``("fingerprint", hex)``,
  ``("project", project)`` (a project the send created; the panel switches
  to it, so the next send does not create it again);
- then exactly one final message: ``("done", result)``, ``("error", text)``,
  ``("cancelled", text)`` or ``("revoked", text)`` (the manager answered
  401: the stored token is removed, BA-NET-8).

A ``threading.Event`` cancels it; it is checked between steps and between
upload chunks, and ``cancel()`` also runs the abort hooks (cutting an open
socket) and kills a running packing child at once.  A second event resumes a task that waits on
findings (**Send anyway**); cancel ends that wait too.  Nothing here touches
``bpy``; the thread gets plain values only.
"""

import queue
import threading
import time
import traceback

from . import store
from .errors import AddonError, Cancelled, StoreRefused, TokenRevoked, clean_text, redact

PROGRESS_INTERVAL = 0.2
STOP_TIMEOUT = 5.0
# How often a waiting task calls its keep-alive (the send touches its work folder).
KEEPALIVE_INTERVAL = 60.0
# A task that posted its final message is joined this long before the next one starts.
FINISHED_JOIN = 1.0
FALLBACK_TEXT = "Unexpected error; the task stopped."
FINAL_KINDS = frozenset({'done', 'error', 'cancelled', 'revoked'})
BUSY_TEXT = "A send is already running."


class TaskBusy(AddonError):
    """Another task is still running (PF-E9)."""

    def __init__(self):
        super().__init__(BUSY_TEXT)


class TaskContext:
    """What a task function gets: posting, cancel checks, the resume wait.

    ``secrets`` are replaced by ``***`` in the text of an unexpected error.
    ``store_folder`` (when set) is where a 401 removes the token.
    """

    def __init__(self, messages, clock=time.monotonic):
        self.messages = messages
        self.cancel_event = threading.Event()
        self.resume_event = threading.Event()
        self.secrets = []
        self.store_folder = None
        self._clock = clock
        self._last_progress = None
        self._last_stage = None
        self._lock = threading.Lock()
        self._aborts = []
        self._child = None

    def post(self, kind, *payload):
        self.messages.put((kind,) + payload)

    def stage(self, text):
        self.post('stage', text)

    def progress(self, done, total):
        """Post progress at most every 0.2 s; the last one (``done == total``) always."""
        now = self._clock()
        if done < total and self._last_progress is not None and now - self._last_progress < PROGRESS_INTERVAL:
            return
        self._last_progress = now
        self.post('progress', done, total)

    def stage_percent(self, text, done, total):
        """Post ``("stage", "<text> <n> %")`` at most every 0.2 s; the last one (``done == total``) always.

        For a step before the upload (zipping): the panel's progress bar
        reads as the upload, so this step's share goes in the stage text.
        """
        now = self._clock()
        if done < total and self._last_stage is not None and now - self._last_stage < PROGRESS_INTERVAL:
            return
        self._last_stage = now
        self.stage(f"{text} {int(done * 100 / total) if total else 100} %")

    def check_cancel(self):
        if self.cancel_event.is_set():
            raise Cancelled()

    def wait_for_resume(self, keepalive=None, interval=KEEPALIVE_INTERVAL):
        """Wait for **Send anyway** (``resume``); ``Cancelled`` when the task is cancelled instead.

        ``keepalive()`` is called every ``interval`` seconds while waiting.
        """
        while not self.resume_event.wait(interval):
            if keepalive is not None:
                keepalive()
        self.check_cancel()
        self.resume_event.clear()

    def add_abort(self, hook):
        """Run ``hook()`` (from the cancelling thread) when the task is cancelled."""
        with self._lock:
            self._aborts.append(hook)
        if self.cancel_event.is_set():
            hook()

    def remove_abort(self, hook):
        with self._lock:
            if hook in self._aborts:
                self._aborts.remove(hook)

    def set_child(self, proc):
        """Keep the running packing child (``None`` when it ended), so a stop can kill it."""
        with self._lock:
            self._child = proc

    def cancel(self):
        self.cancel_event.set()
        self.resume_event.set()
        with self._lock:
            hooks = list(self._aborts)
        for hook in hooks:
            try:
                hook()
            except Exception:  # an abort hook must never stop the cancel
                pass
        self.kill_child()

    def kill_child(self):
        with self._lock:
            proc = self._child
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass


class Task:
    """One background task: ``target(ctx, *args)`` in a daemon thread; its return value is ``done``'s result."""

    def __init__(self, name, target, args=(), clock=time.monotonic):
        self.name = name
        self.messages = queue.SimpleQueue()
        self.ctx = TaskContext(self.messages, clock)
        self.finished = threading.Event()
        self._target = target
        self._args = args
        self.thread = threading.Thread(target=self._run, name=f"sethlans-{name}", daemon=True)

    def start(self):
        self.thread.start()
        return self

    def is_alive(self):
        return self.thread.is_alive()

    def is_running(self):
        """``True`` until the task is about to post its final message."""
        return not self.finished.is_set()

    def cancel(self):
        self.ctx.cancel()

    def resume(self):
        """**Send anyway** after a findings pause."""
        self.ctx.resume_event.set()

    def stop(self, timeout=STOP_TIMEOUT):
        """Cancel, wait up to ``timeout`` seconds, then kill a packing child still running (unregister)."""
        self.cancel()
        self.thread.join(timeout)
        self.ctx.kill_child()
        return not self.thread.is_alive()

    def drain(self):
        """Every message waiting now, in order (for the main thread's timer)."""
        found = []
        while True:
            try:
                found.append(self.messages.get_nowait())
            except queue.Empty:
                return found

    def _run(self):
        final = ('error', FALLBACK_TEXT)
        try:
            final = self._outcome()
        except Exception:  # a handler failed; the fallback text is posted
            pass
        finally:
            # The arguments and secrets (a pairing code, the token) are not kept once the task ends (BA-NET-5).
            self._target = self._args = None
            self.ctx.secrets.clear()
            # ``finished`` first: a main thread that drains the final message may start the next task at once.
            # Each task has its own queue, so the next task's messages never mix with this one's.
            self.finished.set()
            self.ctx.post(*final)

    def _outcome(self):
        """The final message of the target's run."""
        ctx = self.ctx
        try:
            result = self._target(ctx, *self._args)
        except Cancelled as exc:
            return ('cancelled', exc.text)
        except TokenRevoked as exc:
            self._forget_token()
            return ('revoked', exc.text)
        except AddonError as exc:
            return ('error', exc.text)
        except Exception as exc:  # the final message must always be posted
            return ('error', unexpected_text(exc, ctx.secrets))
        return ('done', result)

    def _forget_token(self):
        if self.ctx.store_folder:
            try:
                store.forget_token(self.ctx.store_folder)
            except (OSError, StoreRefused):
                pass


def unexpected_text(exc, secrets=()):
    """The shown text of an unexpected exception: its type, its message and where, secrets replaced."""
    frames = traceback.extract_tb(exc.__traceback__)
    where = f" ({frames[-1].name}, line {frames[-1].lineno})" if frames else ''
    message = redact(f"{exc.__class__.__name__}: {exc}", secrets)
    return clean_text(f"Unexpected error{where}: {message}")


class TaskSlot:
    """The one task slot: ``start`` refuses while a task's thread is alive (PF-E9)."""

    def __init__(self):
        self._lock = threading.Lock()
        self._task = None

    @property
    def current(self):
        with self._lock:
            return self._task

    def running(self):
        """``True`` while a task has not posted its final message (PF-E9)."""
        task = self.current
        return task is not None and task.is_running()

    def start(self, name, target, *args):
        """Start ``target(ctx, *args)`` as the one task, or raise ``TaskBusy``.

        A task that already posted its final message is not busy: it is
        joined briefly, so a task started while draining ``done`` is not
        refused.
        """
        with self._lock:
            old = self._task
            if old is not None and old.is_running():
                raise TaskBusy()
            if old is not None:
                old.thread.join(FINISHED_JOIN)
            self._task = Task(name, target, args)
            return self._task.start()

    def stop(self, timeout=STOP_TIMEOUT):
        """Stop the current task (unregister); ``True`` when no thread is left."""
        task = self.current
        return True if task is None else task.stop(timeout)
