# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How a Waitress connection waits for the upload check (issue #592).

The states of a request with a large body, all of them the network
thread's (the gate thread only answers a ``Check``, ``upload_gate``):

1. *Headers*: Waitress parses them. A request that needs no check goes on
   exactly as in Waitress.
2. *Waiting*: the parser hides ``Expect: 100-continue`` and keeps the bytes
   that came with the headers, at most the rest of one read
   (``recv_bytes``): the channel is not ``readable()`` until the answer,
   so TCP holds the client back. The parser gives the last byte of the
   headers back to the channel's loop and keeps it too, so there is
   always something to replay.
3. *Answered*: ``writable()`` says so at the loop's next pass (the gate
   wakes the loop; past the time limit the pass itself finds it, within
   ``asyncore_loop_timeout``, a second). ``handle_write`` then gives the
   kept bytes to ``received()``, as if they had just arrived: accepted, the
   request goes on from the end of its headers (``100 Continue`` included);
   refused, it is complete with its error and the kept bytes are dropped,
   since the error closes the connection.

The answer is applied in ``handle_write`` and not in ``readable()``: Waitress
may close the channel while it handles bytes, and the loop allows for that
only while it handles events.

An accepted body is stored only while the disk has room for it
(``disk_reserve``): looked at before the first byte, with the size the
headers name, and again every ``CHECK_STEP`` bytes. A body stopped on its way
is complete with its error, and what was stored of it is freed.

A connection that closes while it waits (time-out, server stop) gives its
place in the queue back. A client that goes away unseen is noticed when
the answer is applied, or at the next read.

Used of Waitress 3.0.x: the parser's ``received()`` returns the bytes it
took and is offered the rest; ``headers_finished``, ``expect_continue``,
``completed``, ``error``; the channel's ``received()``, ``readable()``,
``writable()``, ``handle_write()``, ``del_channel()``, ``will_close``,
``close_when_flushed``. ``upload_selftest`` runs all of it at start.
"""

from __future__ import annotations

import functools
import weakref

from waitress.channel import HTTPChannel
from waitress.parser import HTTPRequestParser

from sethlans_manager import disk_reserve
from sethlans_manager.upload_refusals import Unauthorized


class GatedParser(HTTPRequestParser):
    """A request parser that waits at the end of the headers while ``needs_check``."""

    channel = None  # a weak proxy of the ``GatedChannel``
    needs_check = False  # set by the subclass's ``parse_header``
    check = None  # the pending ``upload_gate.Check`` while the request waits
    _kept = b''
    _answered = False
    _looked_at = None  # the body bytes at the last look at the disk, once the body is accepted

    def begin_check(self):
        """``(error, check)``, see ``UploadGate.begin``."""
        if self.channel.upload_refused:
            # A pipelined request behind a refused one is never run: no lookup.
            return Unauthorized("The connection is closing."), None
        return self.channel.server.upload_gate.begin(self.path, self.headers)

    def no_room(self, size: int):
        """The error when the disk has no room for ``size`` more bytes, see ``UploadGate.no_room``."""
        return self.channel.server.upload_gate.no_room(self.path, size)

    def received(self, data):
        if self.check is not None:
            return self._replay(data) if self._answered else self._keep(data)
        consumed = super().received(data)
        if self.needs_check and self.headers_finished and not self.completed:
            self.needs_check = False
            error, self.check = self.begin_check()
            if error is not None:
                self._refuse(error)
            elif self.check is None:
                self._accept()
            else:
                self._expects_continue, self.expect_continue = self.expect_continue, False
                self.channel.waiting = self
                return consumed - 1
        elif self._looked_at is not None and not self.completed and self._disk_filled_up():
            return len(data)
        return consumed

    def _accept(self) -> bool:
        """The sender may upload: True when the disk has room too, else the request is refused."""
        error = self.no_room(self.content_length)
        if error is not None:
            self._refuse(error)
            return False
        self._looked_at = 0
        return True

    def _disk_filled_up(self) -> bool:
        """Another look at the disk once enough of the body has come; True: the request is refused."""
        if self.body_bytes_received - self._looked_at < disk_reserve.CHECK_STEP:
            return False
        self._looked_at = self.body_bytes_received
        error = self.no_room(0)
        if error is not None:
            self._refuse(error)
        return error is not None

    def _keep(self, data):
        self._kept += data
        return len(data)

    def answered(self) -> bytes:
        """The check has its answer: the bytes to give to the channel's ``received()``."""
        self._answered = True
        kept, self._kept = self._kept, b''
        return kept

    def _replay(self, data):
        error, self.check = self.check.error, None
        if error is not None:
            self._refuse(error)
            return len(data)
        if not self._accept():
            return len(data)
        self.expect_continue = self._expects_continue
        return 1  # the last byte of the headers, parsed before

    def _refuse(self, error) -> None:
        if self.channel is not None:
            self.channel.upload_refused = True
        self.error = error
        self.completed = True
        # Else Waitress sends 100 Continue and reads the body after all.
        self.expect_continue = False


def _new_parser(parser_class, channel, adj):
    parser = parser_class(adj)
    parser.channel = channel
    return parser


class GatedChannel(HTTPChannel):
    """A connection that reads nothing while a request of it ``waiting`` for the upload check."""

    parser_class = GatedParser
    upload_refused = False
    waiting = None  # the parser of that request

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Waitress calls ``self.parser_class(adj)``: each parser knows its connection.
        # Weakly: a body spilled to a temporary file is freed with its channel, as in
        # Waitress; in a reference cycle it would wait for the garbage collector.
        self.parser_class = functools.partial(_new_parser, type(self).parser_class, weakref.proxy(self))

    def readable(self):
        return self.waiting is None and super().readable()

    def writable(self):
        return self._answer_ready() or super().writable()

    def handle_write(self):
        if self._answer_ready():
            parser, self.waiting = self.waiting, None
            # The loop comes back for what this leaves to send.
            self.received(parser.answered())
        else:
            super().handle_write()

    def _answer_ready(self) -> bool:
        if self.waiting is None:
            return False
        gate = self.server.upload_gate
        if gate.stopped:
            # No answer will come; ``handle_write`` closes the connection.
            self.will_close = True
        if self.will_close or self.close_when_flushed:
            return False
        return gate.settled(self.waiting.check)

    def del_channel(self, map=None):
        super().del_channel(map)
        if self.waiting is not None:
            self.server.upload_gate.cancel(self.waiting.check)
            self.waiting = None
