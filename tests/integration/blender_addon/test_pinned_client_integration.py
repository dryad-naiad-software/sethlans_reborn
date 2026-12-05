# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender add-on's pinned client against a real loopback HTTPS server
(BA-NET-3, -4, -8 and BA-UP-3).

Real parts: ``core.tls_client``, ``core.api.Client`` and ``core.multipart``
over a real TLS socket to the server of ``_addon_server`` (the self-signed
certificate of ``tests/unit/worker/_tls_loopback.py``).  Nothing is mocked.
The server's records are read after its ``with`` block, when every handler
thread has been joined.  The cancel tests are in
``test_pinned_client_cancel_integration.py``.
"""
import email.parser
import email.policy
import gc
import warnings

import pytest

from blender_addon.sethlans.core import tls_client
from blender_addon.sethlans.core.api import Client
from blender_addon.sethlans.core.errors import (
    CERT_CHANGED_TEXT, REVOKED_TEXT, AddonError, ApiError, CertificateChanged, NetworkError, TokenRevoked,
)
from blender_addon.sethlans.core.multipart import CHUNK_SIZE
from tests.integration.blender_addon._addon_server import Answer, json_answer, serving
from tests.unit.worker._tls_loopback import _self_signed

TOKEN = 'loopback-test-token'
ME_PATH = '/api/client-tokens/me/'
PROJECTS_PATH = '/api/projects/'
ASSETS_PATH = '/api/assets/'
ME = {'token_id': 7, 'name': 'Loopback box', 'username': 'artist', 'addon_version': '0.1.0'}
OVER_LIMIT = b'{"pad": "' + b'a' * (2 * 1024 * 1024) + b'"}'  # a 2 MiB JSON answer


def _host_port(server):
    return '127.0.0.1', int(server.url.rsplit(':', 1)[1])


def test_first_contact_fetches_the_certificate_hash_and_sends_nothing(tmp_path):
    """BA-NET-3: the fetched fingerprint is the server certificate's SHA-256; no request is sent."""
    with serving(tmp_path, {}) as server:
        fingerprint = tls_client.fetch_fingerprint(*_host_port(server))

    assert fingerprint == server.fingerprint
    assert server.requests == []
    assert not any(server.first_bytes)


def test_pinned_get_with_the_fetched_fingerprint_succeeds(tmp_path):
    """BA-NET-4, BA-UP-4: a GET pinned to the fetched fingerprint gets its answer; the token rides in the header."""
    with serving(tmp_path, {ME_PATH: json_answer(200, ME)}) as server:
        fingerprint = tls_client.fetch_fingerprint(*_host_port(server))
        answer = Client(server.url, fingerprint, TOKEN).me()

    assert answer == ME
    [request] = server.requests
    assert (request.method, request.path) == ('GET', ME_PATH)
    assert request.headers['authorization'] == f'Bearer {TOKEN}'
    assert b'G' in server.first_bytes  # the byte probe the next test relies on sees a request


def test_a_different_certificate_fails_before_any_request_byte(tmp_path):
    """BA-NET-4: pinned to another certificate, no byte reaches the server and the error is the changed text."""
    other = tmp_path / 'other'
    other.mkdir()
    pin = _self_signed(other)[2]
    with serving(tmp_path, {ME_PATH: json_answer(200, ME)}) as server:
        assert pin != server.fingerprint
        with pytest.raises(CertificateChanged) as caught:
            Client(server.url, pin, TOKEN).me()

    assert caught.value.text == CERT_CHANGED_TEXT
    assert server.requests == []
    assert not any(server.first_bytes)


def _refusal(call):
    """``(type, text)`` of the ``AddonError`` that ``call()`` raises, else ``None``.

    The exception stays in a reference cycle (this frame holds it and its
    traceback holds this frame), as an error kept by its handler does, so
    only the cycle collector frees what the failed call left behind.
    """
    try:
        call()
    except AddonError as exc:
        kept = exc
        return type(kept), kept.text
    return None


@pytest.mark.parametrize('answer, error, text', [
    pytest.param(Answer(302, headers=(('Location', ME_PATH),)), ApiError, 'HTTP 302 (a redirect, which is not followed)',
                 id='redirect-not-followed'),
    pytest.param(json_answer(200, OVER_LIMIT), NetworkError, 'larger than 1 MiB', id='2-mib-with-length'),
    pytest.param(json_answer(200, OVER_LIMIT, content_length=False), NetworkError, 'larger than 1 MiB',
                 id='2-mib-until-close'),
    pytest.param(json_answer(401, {'detail': 'Invalid token.'}, headers=(('WWW-Authenticate', 'Bearer'),)),
                 TokenRevoked, REVOKED_TEXT, id='401-token-revoked'),
])
def test_refused_answers(tmp_path, answer, error, text):
    """BA-NET-8: a 3xx is an error and not followed; a JSON answer over 1 MiB is refused; a 401 means revoked.

    Also guards the bug where a refused answer left its socket open: the
    response was never closed, so the socket waited for garbage collection
    (a ``ResourceWarning``).  The error is left in a reference cycle and
    collected inside the warning check, so a leaked socket is reported here.
    """
    routes = {PROJECTS_PATH: answer, ME_PATH: json_answer(200, ME)}
    with serving(tmp_path, routes) as server, warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter('always', ResourceWarning)
        raised = _refusal(Client(server.url, server.fingerprint, TOKEN).projects)
        gc.collect()

    assert raised is not None and raised[0] is error
    assert text in raised[1]
    assert [(r.method, r.path) for r in server.requests] == [('GET', PROJECTS_PATH)]
    assert [str(w.message) for w in seen if issubclass(w.category, ResourceWarning)] == []


def _form_parts(request):
    """The parts of a ``multipart/form-data`` request body, by field name."""
    head = b'Content-Type: ' + request.headers['content-type'].encode('ascii') + b'\r\n\r\n'
    message = email.parser.BytesParser(policy=email.policy.HTTP).parsebytes(head + request.body)
    return {part.get_param('name', header='content-disposition'): part for part in message.iter_parts()}


def test_streamed_upload_arrives_intact(tmp_path):
    """BA-UP-3, BA-UP-4: the streamed scene body arrives whole, its length as announced, its parts as sent."""
    scene = tmp_path / 'packed.blend'
    data = bytes(range(256)) * (CHUNK_SIZE // 256 + 4)  # more than one chunk, every byte value
    scene.write_bytes(data)
    progress = []
    with serving(tmp_path, {ASSETS_PATH: json_answer(201, {'id': 5})}) as server:
        client = Client(server.url, server.fingerprint, TOKEN)
        answer = client.upload_scene('project-1', 'shot-010', scene, 'shot.blend',
                                     lambda done, total: progress.append((done, total)))

    assert answer == {'id': 5}
    [request] = server.requests
    assert (request.method, request.path) == ('POST', ASSETS_PATH)
    assert request.headers['authorization'] == f'Bearer {TOKEN}'
    assert request.headers['content-type'].startswith('multipart/form-data; boundary=sethlans-')
    assert int(request.headers['content-length']) == len(request.body)
    assert progress[-1] == (len(request.body), len(request.body))
    parts = _form_parts(request)
    assert sorted(parts) == ['blend_file', 'name', 'project']
    assert parts['project'].get_payload(decode=True) == b'project-1'
    assert parts['name'].get_payload(decode=True) == b'shot-010'
    blend = parts['blend_file']
    assert (blend.get_filename(), blend.get_content_type()) == ('shot.blend', 'application/octet-stream')
    assert blend.get_payload(decode=True) == data
