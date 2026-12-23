# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A slow credential lookup holds up only the upload it is for (issue #592).

Each test starts a real Waitress listener with the manager's channel
class and talks to it over loopback sockets. The worker token's database
row is a stand-in whose lookup waits for the test's go-ahead.
"""

import gc
import socket
import struct
import tempfile
import threading
import time
import weakref

import pytest
from waitress.compat import WIN

from sethlans_manager import upload_auth
from sethlans_manager.upload_accepted import AcceptedCredentials
from sethlans_manager.upload_refusals import LookupBudget

from ._upload_gate_listener import OUTPUT, SECONDS, HeldLookup, Listener, get, upload
from .test_waitress_body_limits import EXPECT, LARGE, _read_all, _recv, _statuses


@pytest.fixture
def lookup(mocker, monkeypatch):
    monkeypatch.setattr(upload_auth, 'budget', LookupBudget(seconds=60))
    monkeypatch.setattr(upload_auth, 'accepted', AcceptedCredentials())
    fake = HeldLookup()
    mocker.patch('rest_framework.authtoken.models.Token', fake)
    yield fake
    fake.go.set()


@pytest.fixture
def listener(lookup):
    running = Listener()
    yield running
    lookup.go.set()
    running.stop()
    thread = running.server.upload_gate.thread
    if thread is not None:
        thread.join(SECONDS)
        assert not thread.is_alive()


def _assert_nothing_sent(sock):
    sock.setblocking(False)
    with pytest.raises(BlockingIOError):
        sock.recv(1)
    sock.settimeout(SECONDS)


def test_a_slow_lookup_does_not_delay_another_connection(listener, lookup):
    """#592: other requests are answered while a lookup hangs, and the upload
    that waits for it gets through afterwards, every byte once."""
    body = bytes(range(256)) * (LARGE // 256)
    with listener.connect() as sock:
        sock.sendall(upload('Connection: close\r\n') + body[:20_000])
        lookup.wait_started()
        assert listener.small_request() == [200]
        lookup.go.set()
        sock.sendall(body[20_000:])
        assert _statuses(_read_all(sock)) == [200]
    assert listener.calls == [('/small', b''), (OUTPUT, body)]


def test_a_waiting_connection_reads_no_more(listener, lookup):
    """#592: a waiting upload costs at most one read of memory."""
    with listener.connect() as sock:
        sock.sendall(upload() + b'x' * 60_000)
        lookup.wait_started()
        listener.small_request()
        kept = listener.on_loop(lambda: [len(c.waiting._kept) for c in listener.channels() if c.waiting])
        assert len(kept) == 1
        assert kept[0] <= listener.server.adj.recv_bytes


@pytest.mark.parametrize('length', [LARGE, None], ids=['length', 'chunked'])
def test_refused_before_the_body(listener, lookup, length):
    """#592: a refusal by the gate thread is sent before any body, with no ``100 Continue``."""
    lookup.found = False
    lookup.go.set()
    with listener.connect() as sock:
        sock.sendall(upload(EXPECT, length))
        response = _recv(sock)
    assert _statuses(response) == [401]
    assert b'upload_auth_required' in response
    assert listener.calls == []


def test_100_continue_only_after_the_check(listener, lookup):
    """#592: the client is asked for the body once its credential is accepted, not before."""
    with listener.connect() as sock:
        sock.sendall(upload(EXPECT + 'Connection: close\r\n'))
        lookup.wait_started()
        assert listener.small_request() == [200]
        _assert_nothing_sent(sock)
        lookup.go.set()
        assert _recv(sock, until=b'\r\n\r\n') == b'HTTP/1.1 100 Continue\r\n\r\n'
        sock.sendall(b'x' * LARGE)
        assert _statuses(_read_all(sock)) == [200]
    assert listener.calls[-1] == (OUTPUT, b'x' * LARGE)


@pytest.mark.parametrize('expect', ['', EXPECT], ids=['plain', 'expect'])
def test_pipelined_requests_keep_their_order(listener, lookup, expect):
    """#592: uploads accepted while an earlier request is still served wait their turn:
    its answer, then ``100 Continue``, then the body; each request runs once, in order."""
    chunks = b'3\r\nabc\r\n2\r\nde\r\n0\r\n\r\n'
    rest = chunks + upload(length=None, token='other') + chunks + get('/last', close=True)
    first_may_end = listener.hold['/first'] = threading.Event()
    with listener.connect() as sock:
        sock.sendall(get('/first') + upload(expect, length=None) + (b'' if expect else rest))
        lookup.wait_started()
        lookup.go.set()
        listener.wait_until(lambda: listener.on_loop(lambda: not any(c.waiting for c in listener.channels())))
        _assert_nothing_sent(sock)
        first_may_end.set()
        response = b''
        if expect:
            response = _recv(sock, until=b' 100 Continue\r\n\r\n')
            assert _statuses(response) == [200, 100]
            sock.sendall(rest)
        response += _read_all(sock)
    assert [code for code in _statuses(response) if code != 100] == [200] * 4
    assert listener.calls == [('/first', b''), (OUTPUT, b'abcde'), (OUTPUT, b'abcde'), ('/last', b'')]


def test_an_aborted_upload_frees_its_temporary_file(listener, lookup, monkeypatch, tmp_path):
    """#592: the file of a half-sent body goes with its connection, not with the next garbage collection."""
    monkeypatch.setattr(tempfile, 'tempdir', str(tmp_path))
    lookup.go.set()
    spilled = []

    def find_spilled():
        for channel in listener.channels():
            body = channel.request.body_rcv.getbuf() if channel.request else None
            if body is not None and body.overflowed:
                spilled.append(weakref.ref(body.getfile()))
        return spilled

    gc.disable()
    try:
        with listener.connect() as sock:
            sock.sendall(upload() + b'x' * (LARGE - 1))
            listener.wait_until(lambda: listener.on_loop(find_spilled))
        listener.wait_no_connections()
        listener.wait_until(lambda: spilled[0]() is None)
        assert list(tmp_path.iterdir()) == []
    finally:
        gc.enable()


@pytest.mark.parametrize('reset', [False, True], ids=['closed', 'reset'])
@pytest.mark.parametrize('found', [True, False], ids=['accepted', 'refused'])
def test_a_client_that_leaves_while_it_waits(listener, lookup, reset, found):
    """#592: the answer to a gone client closes its connection; nothing runs, nothing leaks."""
    lookup.found = found
    sock = listener.connect()
    if reset:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack('hh' if WIN else 'ii', 1, 0))
    sock.sendall(upload(EXPECT) + b'x' * 100)
    lookup.wait_started()
    sock.close()
    lookup.go.set()
    listener.wait_no_connections()
    assert listener.calls == []
    assert listener.small_request() == [200]


def test_channel_timeout_while_it_waits(listener, lookup):
    """#592: Waitress may close a waiting connection; the late answer goes nowhere."""
    with listener.connect() as sock:
        sock.sendall(upload())
        lookup.wait_started()
        listener.on_loop(lambda: listener.server.maintenance(time.time() + 10_000))
        assert _read_all(sock) == b''
    lookup.go.set()
    listener.wait_no_connections()
    assert listener.small_request() == [200]


def test_server_stop_while_it_waits(listener, lookup):
    """#592: a stop closes the waiting connection, with its lookup still held, and the
    network loop ends; the gate thread ends with the lookup (the fixture checks that)."""
    with listener.connect() as sock:
        sock.sendall(upload())
        lookup.wait_started()
        listener.stop()
        assert _read_all(sock) == b''
    assert listener.calls == []


def test_a_hung_lookup_answers_503_in_time(listener, lookup, monkeypatch):
    """#592: past the time limit the waiting uploads get 503; the gate works again once the lookup ends."""
    now = [time.monotonic()]
    gate = listener.server.upload_gate
    monkeypatch.setattr(gate, 'clock', lambda: now[0])
    with listener.connect() as first, listener.connect() as second:
        first.sendall(upload())
        lookup.wait_started()
        second.sendall(upload(token='other'))
        listener.wait_until(lambda: gate._queue)
        now[0] += gate.seconds
        for sock in (first, second):
            response = _recv(sock)
            assert _statuses(response) == [503]
            assert b'Retry-After: 1' in response
    assert listener.calls == []
    lookup.go.set()
    with listener.connect() as sock:
        sock.sendall(upload('Connection: close\r\n', token='third') + b'x' * LARGE)
        assert _statuses(_read_all(sock)) == [200]
