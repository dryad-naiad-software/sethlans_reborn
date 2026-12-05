# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cancelling the Blender add-on's pinned client mid-call (BA-UP-1, BA-AD-4).

Real parts: ``core.tls_client`` and ``core.api.Client`` over real sockets to
the servers of ``_addon_server``.  Each call runs in its own thread; the test
waits on the server's events or the socket holder's (no sleeps), cancels,
times the end with a monotonic clock and joins the thread.
"""
import socket
import threading
import time

import pytest

from blender_addon.sethlans.core import tls_client
from blender_addon.sethlans.core.api import Client
from blender_addon.sethlans.core.errors import Cancelled
from tests.integration.blender_addon._addon_server import json_answer, serving, silent_tcp
from tests.unit.worker._tls_loopback import TIMEOUT

TOKEN = 'loopback-test-token'
ME_PATH = '/api/client-tokens/me/'
PROJECTS_PATH = '/api/projects/'
ASSETS_PATH = '/api/assets/'
ME = {'token_id': 7, 'name': 'Loopback box', 'username': 'artist', 'addon_version': '0.1.0'}
CUT_BOUND = 2.0  # seconds; a cut call ends far sooner, an uncut one waits for the server (TIMEOUT)


class _Running:
    """``call()`` in its own thread; its result or exception is kept, never raised in the thread."""

    def __init__(self, call):
        self.result = self.error = None
        self.thread = threading.Thread(target=self._run, args=(call,), daemon=True)
        self.thread.start()

    def _run(self, call):
        try:
            self.result = call()
        except BaseException as exc:  # kept for the test to check, never an unhandled thread exception
            self.error = exc

    def cut(self, cancel, abort):
        """Set ``cancel``, call ``abort()``; the seconds until the call's thread ended (at most ``CUT_BOUND``)."""
        started = time.monotonic()
        cancel.set()
        abort()
        self.thread.join(CUT_BOUND)
        return time.monotonic() - started


@pytest.mark.parametrize('path', [ME_PATH, ASSETS_PATH], ids=['get', 'upload'])
def test_cancel_cuts_a_call_waiting_for_its_answer(tmp_path, path):
    """BA-UP-1, BA-AD-4: a cancel ends a call waiting for a silent manager at once, as ``Cancelled``.

    Guards the abort bug: ``SSLSocket.shutdown`` could send clear text in a
    race, and a shutdown did not wake a read blocked on Windows.
    """
    scene = tmp_path / 'scene.blend'
    scene.write_bytes(b'BLENDER-v405')
    cancel = threading.Event()
    with serving(tmp_path, {path: json_answer(200, ME, hold=True)}) as server:
        client = Client(server.url, server.fingerprint, TOKEN, cancel)
        running = _Running(client.me if path == ME_PATH
                           else lambda: client.upload_scene('project-1', 'shot-010', scene, 'shot.blend'))
        assert server.arrived.wait(TIMEOUT)
        elapsed = running.cut(cancel, client.abort)
    running.thread.join(TIMEOUT)

    assert not running.thread.is_alive()
    assert elapsed < CUT_BOUND
    assert isinstance(running.error, Cancelled)


def _handshake_call(stage, server, cancel):
    """``(call, abort)`` for a call that hangs in the TLS handshake with ``server``."""
    if stage == 'first-contact':
        holder = tls_client.SocketHolder()
        return (lambda: tls_client.fetch_fingerprint(server.host, server.port, holder=holder,
                                                     is_cancelled=cancel.is_set)), holder.abort
    client = Client(f'https://{server.host}:{server.port}', '0' * 64, TOKEN, cancel)
    return client.me, client.abort


@pytest.mark.parametrize('stage', ['first-contact', 'pinned-call'])
def test_cancel_cuts_a_stalled_tls_handshake(stage):
    """BA-UP-1, BA-AD-4: a cancel ends a TLS handshake with a server that never answers, as ``Cancelled``.

    Guards the abort bug: a shutdown did not wake a read blocked on Windows.
    """
    cancel = threading.Event()
    with silent_tcp() as server:
        call, abort = _handshake_call(stage, server, cancel)
        running = _Running(call)
        assert server.hello.wait(TIMEOUT)
        elapsed = running.cut(cancel, abort)
    running.thread.join(TIMEOUT)

    assert not running.thread.is_alive()
    assert elapsed < CUT_BOUND
    assert isinstance(running.error, Cancelled)


SILENT_ADDRESS = '192.0.2.1'  # RFC 5737 documentation range: nothing answers there
PROBE_TIMEOUT = 0.5


@pytest.fixture(scope='module')
def hanging_connect():
    """Skip unless a TCP connect to ``SILENT_ADDRESS`` hangs here (a network with no route fails at once)."""
    probe = socket.socket()
    probe.settimeout(PROBE_TIMEOUT)
    try:
        probe.connect((SILENT_ADDRESS, 9))
    except TimeoutError:
        return
    except OSError as exc:
        pytest.skip(f"a connect to {SILENT_ADDRESS} fails at once here ({exc.__class__.__name__}), "
                    "so there is no hanging connect to cancel")
    finally:
        probe.close()
    pytest.skip(f"something answered at {SILENT_ADDRESS}, so there is no hanging connect to cancel")


class _SeenHolder(tls_client.SocketHolder):
    """A real ``SocketHolder`` that also tells the test when a socket was first published."""

    def __init__(self):
        super().__init__()
        self.published = threading.Event()

    def publish(self, sock):
        super().publish(sock)
        if sock is not None:
            self.published.set()


@pytest.mark.usefixtures('hanging_connect')
def test_cancel_cuts_a_hanging_connect():
    """BA-UP-1, BA-AD-4: a cancel ends a TCP connect to an address that never answers, as ``Cancelled``,
    long before the 10 s connect timeout."""
    cancel, holder = threading.Event(), _SeenHolder()
    running = _Running(lambda: tls_client.fetch_fingerprint(SILENT_ADDRESS, 8080, holder=holder,
                                                            is_cancelled=cancel.is_set))
    try:
        assert holder.published.wait(TIMEOUT)
        elapsed = running.cut(cancel, holder.abort)
    finally:
        cancel.set()
        holder.abort()
        running.thread.join(tls_client.CONNECT_TIMEOUT + TIMEOUT)

    assert not running.thread.is_alive()
    assert elapsed < CUT_BOUND
    assert isinstance(running.error, Cancelled)


def test_abort_does_not_cut_a_sent_non_abortable_post(tmp_path):
    """BA-UP-1: a create the manager has received is not cut by a cancel; its answer still arrives."""
    created = {'id': 'project-1', 'name': 'Shot 010', 'renderer': 'BLENDER'}
    cancel = threading.Event()
    with serving(tmp_path, {PROJECTS_PATH: json_answer(201, created, hold=True)}) as server:
        client = Client(server.url, server.fingerprint, TOKEN, cancel)
        running = _Running(lambda: client.create_project({'name': 'Shot 010', 'renderer': 'BLENDER'}))
        assert server.arrived.wait(TIMEOUT)
        cancel.set()
        client.abort()
        server.release.set()
        running.thread.join(TIMEOUT)

    assert not running.thread.is_alive()
    assert running.error is None
    assert running.result == created
