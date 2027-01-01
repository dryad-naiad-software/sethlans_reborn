# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The start check of how a connection waits for the upload check (issue #592).

``upload_channel`` relies on how Waitress's channel, parser and network
loop work together. :func:`self_test_gate` runs a real channel on a
socket pair through the real loop, answers its check by hand (no thread,
no database), and fails the start when a waiting, a refused, an accepted
or a stopped upload does not go on as it should.
"""

from __future__ import annotations

import socket
from types import SimpleNamespace

from waitress import wasyncore

from sethlans_manager.upload_gate import UploadGate
from sethlans_manager.upload_refusals import Unauthorized

_CONTINUE = b"HTTP/1.1 100 Continue\r\n\r\n"
_KEPT = 100  # body bytes that arrive with the headers
_SECONDS = 5  # the most to wait for an event that comes at once


class _Bench:
    """One connection whose large upload has just been handed to the gate."""

    def __init__(self, channel_class, adj, path: str, length: int):
        self.adj, self.map, self.tasks = adj, {}, []
        self.body = (bytes(range(256)) * (length // 256 + 1))[:length]
        self.gate = UploadGate(lambda: None, judge=lambda _path, _headers: (None, object()),
                               room=lambda _path, _size: None, run_thread=False)
        server = SimpleNamespace(adj=adj, active_channels={}, upload_gate=self.gate, add_task=self.tasks.append)
        self.client, sock = socket.socketpair()
        self.client.settimeout(_SECONDS)
        self.channel = channel_class(server, sock, ('self-test', 0), adj, map=self.map)
        head = b"POST %s HTTP/1.1\r\nContent-Length: %d\r\nExpect: 100-continue\r\n\r\n" % (path.encode('ascii'), length)
        self.channel.received(head + self.body[:_KEPT])
        self.check = self.channel.waiting.check if self.channel.waiting else None

    def turn(self, seconds: float) -> None:
        """One pass of the network loop; it ends at the first event."""
        wasyncore.loop(timeout=seconds, use_poll=self.adj.asyncore_use_poll, map=self.map, count=1)

    def waits(self) -> bool:
        """The connection reads nothing, has sent nothing, and runs nothing."""
        if self.check is None:
            return False
        self.turn(0)
        channel = self.channel
        return bool(self.map) and not (
            self.tasks or channel.sent_continue or channel.readable() or channel.writable())

    def answer(self, error) -> None:
        self.gate.answer(self.check, error)
        self.turn(_SECONDS)

    def close(self) -> None:
        for request in self.channel.requests:
            request.close()
        if self.map:
            self.channel.handle_close()
        self.client.close()


def _refused(bench: _Bench) -> bool:
    """A refused upload is complete with its error and never asks for the body."""
    error = Unauthorized("self-test")
    bench.answer(error)
    channel = bench.channel
    return (bench.tasks == [channel] and [request.error for request in channel.requests] == [error]
            and not channel.sent_continue and not channel.total_outbufs_len)


def _accepted(bench: _Bench) -> bool:
    """An accepted upload is asked for its body, and gets every byte of it once."""
    bench.answer(None)
    channel = bench.channel
    if bench.client.recv(len(_CONTINUE)) != _CONTINUE or bench.tasks or not channel.readable():
        return False
    channel.received(bench.body[_KEPT:])
    if bench.tasks != [channel] or channel.requests[0].error is not None:
        return False
    return channel.requests[0].get_body_stream().read() == bench.body


def _stopped(bench: _Bench) -> bool:
    """A connection that waits when the gate stops is closed."""
    bench.gate.stop()
    bench.turn(_SECONDS)
    return not bench.map and bench.check.answered


def self_test_gate(channel_class, adj, path: str, length: int) -> None:
    """Raise ``RuntimeError`` unless a body of *length* on the upload *path*
    waits for its check and then goes on as answered."""
    for goes_on in (_refused, _accepted, _stopped):
        bench = None
        try:
            bench = _Bench(channel_class, adj, path, length)
            works, cause = bench.waits() and goes_on(bench), None
        except Exception as exc:  # noqa: BLE001 - whatever changed in Waitress, the start must fail clearly
            works, cause = False, exc
        finally:
            if bench is not None:
                bench.close()
        if not works:
            raise RuntimeError(
                f"Waitress did not hold an upload without credentials back as it should "
                f"({goes_on.__name__.strip('_')}); per-path body limits are not working."
            ) from cause
