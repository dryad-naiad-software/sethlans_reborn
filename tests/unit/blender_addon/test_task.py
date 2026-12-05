# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one task slot and the task's context (BA-UP-1, PF-E9, BA-AD-4).

Every thread is joined (``tasks`` fixture); waits have a deadline.
"""
import queue
import threading
import types

import pytest

from blender_addon.sethlans.core import connection, tls_client
from blender_addon.sethlans.core import task as task_module
from blender_addon.sethlans.core.errors import Cancelled
from blender_addon.sethlans.core.task import Task, TaskBusy, TaskContext, TaskSlot

from ._fakes import FINGERPRINT, TOKEN, URL, FakeManager, FakePopen

WAIT = 5


def _finish(task):
    task.thread.join(WAIT)
    assert not task.is_alive()
    return task.drain()


class GatedQueue:
    """A task's message queue that holds the posting thread right after a final message, until ``proceed``."""

    def __init__(self):
        self._queue = queue.SimpleQueue()
        self.proceed = threading.Event()

    def put(self, item):
        self._queue.put(item)
        if item[0] in task_module.FINAL_KINDS:
            self.proceed.wait(WAIT)

    def get(self, timeout=None):
        return self._queue.get(timeout=timeout)

    def get_nowait(self):
        return self._queue.get_nowait()


class TestTaskSlot:
    def test_second_task_is_refused_while_one_runs(self, tasks):
        """BA-UP-1 / PF-E9: at most one task; a second start is refused while the first runs."""
        slot, release = TaskSlot(), threading.Event()
        first = slot.start('send', lambda ctx: release.wait(WAIT))
        tasks.append(first)
        with pytest.raises(TaskBusy) as caught:
            slot.start('check', lambda ctx: None)
        assert caught.value.text == "A send is already running."
        release.set()
        assert _finish(first) == [('done', True)]
        second = slot.start('check', lambda ctx: 'ok')
        tasks.append(second)
        assert _finish(second) == [('done', 'ok')]

    def test_start_right_after_draining_done_is_not_refused(self, tasks, monkeypatch):
        """BA-UP-1: once ``done`` can be drained the task is over, so a start at that moment is not PF-E9,
        even while the old thread is still finishing."""
        monkeypatch.setattr(task_module, 'queue', types.SimpleNamespace(SimpleQueue=GatedQueue, Empty=queue.Empty))
        monkeypatch.setattr(task_module, 'FINISHED_JOIN', 0.01)
        slot = TaskSlot()
        first = slot.start('check', lambda ctx: 'ok')
        tasks.append(first)
        try:
            assert first.messages.get(timeout=WAIT) == ('done', 'ok')
            second = slot.start('check', lambda ctx: 'again')
            tasks.append(second)
            second.messages.proceed.set()
            assert _finish(second) == [('done', 'again')]
        finally:
            first.messages.proceed.set()

    def test_failing_error_handler_still_posts_one_final_error(self, tasks):
        """BA-UP-1: exactly one final message, even when building the error text fails."""
        class Unprintable(Exception):
            def __str__(self):
                raise RuntimeError("no text")

        def target(ctx):
            raise Unprintable()

        task = Task('check', target).start()
        tasks.append(task)
        assert _finish(task) == [('error', task_module.FALLBACK_TEXT)]
        assert task.finished.is_set()


class TestTaskContext:
    def test_cancel_kills_a_running_packing_child(self):
        """BA-UP-1 / BA-AD-4: Cancel kills the packing child at once, not at its next poll."""
        ctx = TaskContext(queue.SimpleQueue())
        proc = FakePopen(on_wait=lambda p: None)(["blender"])
        ctx.set_child(proc)
        ctx.cancel()
        assert proc.killed

    def test_resume_wait_calls_the_keepalive_until_resumed(self):
        """BA-UP-1 step 3: the findings wait calls its keep-alive every interval; Cancel ends it with Cancelled."""
        ctx, calls = TaskContext(queue.SimpleQueue()), []

        def keepalive():
            calls.append(1)
            if len(calls) == 2:
                ctx.resume_event.set()

        ctx.wait_for_resume(keepalive, interval=0.001)
        assert len(calls) == 2
        ctx.cancel()
        with pytest.raises(Cancelled):
            ctx.wait_for_resume(keepalive, interval=0.001)


@pytest.mark.parametrize("status, data, final", [
    (201, {"token": TOKEN, "token_id": 7, "name": "studio-pc", "username": "artist", "addon_version": "1.0.0"}, 'done'),
    (403, {"detail": "The code is wrong, used or expired."}, 'error'),
])
def test_ended_redeem_task_keeps_no_code(user_folder, monkeypatch, status, data, final):
    """BA-NET-5 step 5 (security S2): once a redeem task ends, it holds neither the code nor the token."""
    code = "".join(["ABCD", "EFGH"])  # built at run time, so the test's own constant is not what is found
    manager = FakeManager({('POST', '/api/client-pairing/redeem/'): (status, data)})
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    task = Task('redeem', connection.redeem, (URL, FINGERPRINT, code, str(user_folder), "1.0.0", "4.5.17")).start()
    messages = _finish(task)
    manager.close()
    assert messages[-1][0] == final
    held = [vars(task), vars(task.ctx)]
    assert (task._args, task._target, task.ctx.secrets) == (None, None, [])
    assert not any(code in repr(value) or TOKEN in repr(value) for found in held for value in found.values())
