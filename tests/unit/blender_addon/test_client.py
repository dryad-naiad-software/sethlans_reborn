# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pinned connection and the request client, without a network (BA-NET-4, BA-UP-1).

The loopback TLS checks (pin, redirect, size) are integration test 18.
"""
import hashlib
import http.client
import threading

import pytest

from blender_addon.sethlans.core import api, tls_client
from blender_addon.sethlans.core import client as client_module
from blender_addon.sethlans.core.errors import Cancelled

from ._fakes import FINGERPRINT, TOKEN, URL, FakeManager

DER = b"0\x82fake-certificate"


class FakeTlsSocket:
    """What ``_connect_tls`` returns: a handshaken socket presenting ``DER``."""

    def __init__(self):
        self.closed = False

    def getpeercert(self, binary_form=False):
        return DER

    def settimeout(self, value):
        pass

    def close(self):
        self.closed = True


def test_pinned_connection_never_reconnects_by_itself(monkeypatch):
    """BA-NET-4: auto_open is off, so http.client cannot open a second, unchecked connection after a close."""
    monkeypatch.setattr(tls_client, '_connect_tls', lambda *args, **kwargs: FakeTlsSocket())
    conn = tls_client.open_pinned("192.0.2.10", 8080, hashlib.sha256(DER).hexdigest())
    conn.close()
    with pytest.raises(http.client.NotConnected):
        conn.request('GET', '/api/client-tokens/me/')


BODY = {"name": "Shot one"}


@pytest.mark.parametrize('call, method, path, cut', [
    (lambda c: c.create_project(BODY), 'POST', '/api/projects/', False),
    (lambda c: c.create_job(BODY), 'POST', '/api/jobs/', False),
    (lambda c: c.create_animation(BODY), 'POST', '/api/animations/', False),
    (lambda c: c.redeem("ABCDEFGH", "studio-pc", "1.0.0", "4.5.17"), 'POST', '/api/client-pairing/redeem/', False),
    (lambda c: c.projects(), 'GET', '/api/projects/', True),
], ids=['create-project', 'create-job', 'create-animation', 'redeem', 'project-list-is-cut'])
def test_cancel_after_a_create_request_is_sent_is_not_honoured(monkeypatch, call, method, path, cut):
    """BA-UP-1: a Cancel during a create or redeem request is not honoured once it is sent (it runs to its
    answer, so the manager never holds a row the add-on does not know of); a read like the project list is cut."""
    manager = FakeManager({(method, path): (201, {"id": "x"})})
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    cancel = threading.Event()
    manager.cancel_event = cancel
    client = api.Client(URL, FINGERPRINT, TOKEN, cancel)

    def cancel_now(conn):
        cancel.set()
        client.abort()

    manager.hook = cancel_now
    try:
        if cut:
            with pytest.raises(Cancelled):
                call(client)
        else:
            assert call(client) == {"id": "x"}
        assert manager.conns[0].published is cut
    finally:
        manager.close()


def test_form_sends_a_text_only_body_and_is_not_abortable(monkeypatch):
    """UP-NET-1 / UP-SND-4, chunk 5d1: ``PinnedClient.form`` posts the fields with Content-Type, exact
    Content-Length, bearer token and its own User-Agent; a cancel set during the send does not abort it."""
    manager = FakeManager({('POST', '/api/assets/'): (201, {"id": "a"})})
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    cancel = threading.Event()
    client = client_module.PinnedClient(URL, FINGERPRINT, TOKEN, cancel)
    client.user_agent = "sethlans-other"
    manager.hook = lambda conn: cancel.set()
    try:
        assert client.form('/api/assets/', [("project", "p-1"), ("name", "Shot")]) == {"id": "a"}
        conn = manager.conns[0]
        headers = conn.headers
        assert headers['Content-Type'].startswith("multipart/form-data; boundary=sethlans-")
        assert int(headers['Content-Length']) == len(conn.body)
        assert b'name="project"\r\n\r\np-1\r\n' in conn.body and b"filename" not in conn.body
        assert headers['Authorization'] == f"Bearer {TOKEN}" and headers['User-Agent'] == "sethlans-other"
        assert conn.published is False
    finally:
        manager.close()


def test_the_blender_client_keeps_its_user_agent(monkeypatch):
    """BA-NET-8, chunk 5d1: ``api.Client`` still sends ``sethlans-blender-addon`` and the shared default differs."""
    manager = FakeManager({('GET', '/api/projects/'): (200, [])})
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    try:
        api.Client(URL, FINGERPRINT, TOKEN).projects()
        assert manager.conns[0].headers['User-Agent'] == "sethlans-blender-addon"
        assert client_module.PinnedClient.user_agent == "sethlans-client"
    finally:
        manager.close()
