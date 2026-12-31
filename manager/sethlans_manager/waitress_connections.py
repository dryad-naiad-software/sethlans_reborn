# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Closing the open connections of a Waitress server that stops (#887).

``server.close()`` closes the listener only, and the server's loop runs until
its last connection is gone. Caddy keeps its connections open for the next
request, so without this every stop took ten seconds, far longer than the
launcher and Docker wait before they kill the manager.

A connection with a request in the app is left alone until it is answered.
``close_when_flushed`` is the mark Waitress's own request threads set for a
connection to be closed: what is still to be sent goes out first, and the
server's loop thread does the closing.
"""
import time

POLL_SECONDS = 0.05


def _close_idle(server) -> bool:
    """Mark every connection without a request; True while any is still open."""
    channels = list(server.active_channels.values())
    for channel in channels:
        with channel.requests_lock:  # the server's loop adds a request under it
            if not channel.requests:
                channel.close_when_flushed = True
    return bool(channels)


def close_idle_now(server) -> None:
    """Before the listener closes: mark the idle connections and wake the server's loop."""
    if _close_idle(server):
        server.pull_trigger()


def finish(servers, timeout: float) -> None:
    """After the listeners closed: close each connection once its request is answered, at most ``timeout`` seconds."""
    deadline = time.monotonic() + timeout
    while any([_close_idle(server) for server in servers]) and time.monotonic() < deadline:
        time.sleep(POLL_SECONDS)
