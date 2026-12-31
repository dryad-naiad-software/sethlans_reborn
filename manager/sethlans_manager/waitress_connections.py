# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Stopping a Waitress server in order (#887).

``server.close()`` from another thread is not enough. It closes the listener
and the trigger (the socket or pipe that wakes the server's loop) while the
loop may be waiting on them, which can crash the loop. Without the trigger a
large answer still being sent is cut off. And the loop runs until its last
connection is gone, while Caddy keeps its connections open for the next request.

So every socket is touched on the server's own loop thread, by a function
handed over through the trigger:

1. the listener closes, and connections without a request are marked to be
   closed. ``close_when_flushed`` is the mark Waitress's own request threads
   set: what is still to be sent goes out first;
2. a connection with a request in the app is left alone until it is answered;
3. once no connection is open and no request thread works, nothing can use the
   trigger any more. It closes last, and the loop ends.

A server whose requests outlast the time limit keeps its trigger: closing it
would cut those answers, and on POSIX a late wake-up could write into another
file that got its number. The process ends then anyway.
"""
import logging
import threading
import time

from waitress import wasyncore

logger = logging.getLogger(__name__)

POLL_SECONDS = 0.05


def check_internals(server) -> None:
    """Raise ``RuntimeError`` at start when Waitress no longer has what :func:`stop` uses."""
    accepted = []
    channel = server.channel_class
    dispatcher = server.task_dispatcher
    try:
        server.trigger.pull_trigger(lambda: accepted.append(True))  # runs at the loop's first pass
        known = (isinstance(server.active_channels, dict) and isinstance(server, wasyncore.dispatcher)
                 and hasattr(channel, "close_when_flushed") and "requests_lock" in channel.__init__.__code__.co_names
                 and isinstance(dispatcher.active_count, int) and hasattr(dispatcher, "queue") and hasattr(dispatcher, "lock"))
    except (AttributeError, TypeError) as exc:
        raise RuntimeError("Waitress changed; the manager could not stop it in order.") from exc
    if not known:
        raise RuntimeError("Waitress changed; the manager could not stop it in order.")


# On the server's loop thread

def _close_idle(server) -> None:
    for channel in list(server.active_channels.values()):
        with channel.requests_lock:
            if not channel.requests:
                channel.close_when_flushed = True


def _stop_accepting(server, stopped: threading.Event) -> None:
    try:
        wasyncore.dispatcher.close(server)  # the listener only; the trigger still works
        _close_idle(server)
    finally:
        stopped.set()


# On the thread that stops the manager

def _in_use(server) -> bool:
    """Whether a connection is open or a request thread may still wake the loop."""
    dispatcher = server.task_dispatcher
    with dispatcher.lock:
        return bool(server.active_channels or dispatcher.queue or dispatcher.active_count > 0)


class _Stop:
    """The stop of one server; :meth:`step` is called until it returns True."""

    def __init__(self, server, thread):
        self.server, self.thread = server, thread
        self.done = False
        self._asked = False
        self._not_accepting = threading.Event()

    def step(self) -> bool:
        if not self.done:
            try:
                self.done = self._step()
            except Exception:  # noqa: BLE001 - the other server still has to stop
                logger.exception("Could not stop a Waitress server in order")
                self.done = True
        return self.done

    def _step(self) -> bool:
        pull = self.server.trigger.pull_trigger
        if not self.thread.is_alive():  # the loop crashed or never ran
            if not _in_use(self.server):
                self.server.close()
            return True
        if not self._asked:
            self._asked = True
            pull(lambda: _stop_accepting(self.server, self._not_accepting))
        elif self._not_accepting.is_set() and not _in_use(self.server):
            pull(self.server.close)  # last: nothing pulls the trigger after this
            return True
        else:
            pull(lambda: _close_idle(self.server))
        return False


def stop(servers, threads, deadline: float) -> list:
    """Stop every server until ``deadline`` (``time.monotonic``); the threads whose loop is still busy then."""
    stops = [_Stop(server, thread) for server, thread in zip(servers, threads)]
    while not all([item.step() for item in stops]) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
    for item in stops:
        if item.done:
            item.thread.join(timeout=max(deadline - time.monotonic(), 0.5))
    return [item.thread for item in stops if item.thread.is_alive()]
