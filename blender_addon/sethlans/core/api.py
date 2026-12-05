# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's endpoints (BA-UP-4) and the request rules (BA-NET-8).

Every request opens its own pinned connection (``tls_client.open_pinned``),
so the certificate is checked before any byte is sent, and closes it after
the answer.  Rules:

- 10 s to connect, 60 s per read; the scene upload waits longer for its
  answer, since the manager reads the scene before it answers.
- No redirect is followed: any 3xx is an error.
- JSON answers are read up to 1 MiB (more is an error); only
  ``application/json`` bodies are parsed.
- Error text: ``detail``, else the first field error (``"<field>: <message>"``),
  else ``"HTTP <status>"``; cleaned by ``errors.clean_text``.
- 401 on a token call raises ``TokenRevoked``.

The token travels only in the ``Authorization`` header and is never put in
an error text.  ``abort()`` (from another thread) cuts the open socket, so a
cancel never waits for a slow manager.  Requests that cannot be repeated
(creating a project, a job or an animation, the redeem) are not abortable:
cancel is checked before they are sent, and once sent they run to their
answer (bounded by the read timeout), so a cancel never hides something the
manager already did.
"""

import http.client
import json

from . import tls_client
from .errors import ApiError, Cancelled, NetworkError, TokenRevoked, clean_text
from .multipart import MultipartBody
from .pairing import host_port

MAX_JSON_BYTES = 1024 * 1024
# The manager reads the uploaded scene before it answers (up to 30 s queued and 120 s reading).
UPLOAD_ANSWER_TIMEOUT = 180
USER_AGENT = "sethlans-blender-addon"
TOO_LARGE_TEXT = "The manager's answer is larger than 1 MiB."


def error_text(data, status):
    """The text of an error answer (BA-NET-8)."""
    try:
        found = _detail(data) if isinstance(data, dict) else None
        if found is None and isinstance(data, dict):
            found = _first_field_error(data)
        if found is None and isinstance(data, list):
            found = _first_message(data)
    except RecursionError:
        found = None
    return clean_text(found) if found else f"HTTP {status}"


def _first_message(value):
    """The first string in a value made of strings, lists and dicts."""
    if isinstance(value, str):
        return value or None
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    for item in items:
        found = _first_message(item)
        if found:
            return found
    return None


def _detail(data):
    return _first_message(data.get('detail')) if 'detail' in data else None


def _first_field_error(data):
    for field, value in data.items():
        message = _first_message(value)
        if message:
            return message if field == 'non_field_errors' else f"{field}: {message}"
    return None


def _json_type(response):
    return (response.getheader('Content-Type') or '').split(';')[0].strip().lower() == 'application/json'


def _read(response):
    """The answer's JSON (``None`` when empty or not JSON); more than 1 MiB is an error."""
    length = response.getheader('Content-Length')
    if length is not None and length.strip().isdigit() and int(length) > MAX_JSON_BYTES:
        raise NetworkError(TOO_LARGE_TEXT)
    raw = response.read(MAX_JSON_BYTES + 1)
    if len(raw) > MAX_JSON_BYTES:
        raise NetworkError(TOO_LARGE_TEXT)
    if not raw or not _json_type(response):
        return None
    try:
        return json.loads(raw.decode('utf-8'))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None


class Client:
    """Pinned JSON calls to one manager; ``token`` is ``None`` for the anonymous redeem."""

    def __init__(self, manager_url, fingerprint, token=None, cancel_event=None):
        self.manager_url = manager_url
        self.host, self.port = host_port(manager_url)
        self._fingerprint = fingerprint
        self._token = token
        self._cancel = cancel_event
        self._holder = tls_client.SocketHolder()

    def __repr__(self):
        return f"Client({self.manager_url!r})"

    # --- connection -----------------------------------------------------

    def abort(self):
        """Cut the open socket of an abortable request (called from another thread on cancel)."""
        self._holder.abort()

    def _cancelled(self):
        return self._cancel is not None and self._cancel.is_set()

    def _check_cancel(self):
        if self._cancelled():
            raise Cancelled()

    def _headers(self, auth):
        headers = {'Accept': 'application/json', 'User-Agent': USER_AGENT, 'Connection': 'close'}
        if auth:
            if not self._token:
                raise ApiError("Connect to a manager first.")
            headers['Authorization'] = f"Bearer {self._token}"
        return headers

    def _exchange(self, send, abortable):
        """Open a pinned connection, run ``send(conn)``, read the answer; ``(status, data)``.

        Once cancel is set, any failure of an abortable request is
        ``Cancelled``.  A request that is not abortable is checked for
        cancel only before it is sent.
        """
        holder = self._holder if abortable else None
        is_cancelled = self._cancelled if abortable else None
        conn = response = None
        try:
            self._check_cancel()
            conn = tls_client.open_pinned(self.host, self.port, self._fingerprint,
                                          holder=holder, is_cancelled=is_cancelled)
            self._check_cancel()
            send(conn)
            response = conn.getresponse()
            return response.status, _read(response)
        except Exception as exc:
            if abortable and self._cancelled():
                raise Cancelled() from None
            if isinstance(exc, (OSError, http.client.HTTPException)):
                raise tls_client.unreachable(self.host, self.port, exc) from None
            raise
        finally:
            self._holder.clear()
            # With ``Connection: close`` the response owns the socket, so it is closed first.
            if response is not None:
                response.close()
            if conn is not None:
                conn.close()

    def _result(self, status, data, auth, expect_json):
        if 300 <= status < 400:
            raise ApiError(f"The manager answered HTTP {status} (a redirect, which is not followed).", status)
        if status == 401 and auth:
            raise TokenRevoked()
        if not 200 <= status < 300:
            raise ApiError(error_text(data, status), status)
        if expect_json and data is None:
            raise ApiError(f"The manager's answer (HTTP {status}) was not JSON.", status)
        return data

    # --- requests --------------------------------------------------------

    def call(self, method, path, body=None, auth=True, expect_json=True, abortable=True):
        """One JSON request; the parsed answer (``None`` for an empty 2xx when ``expect_json`` is off)."""
        payload = None if body is None else json.dumps(body).encode('utf-8')
        headers = self._headers(auth)
        if payload is not None:
            headers['Content-Type'] = 'application/json'

        def send(conn):
            conn.request(method, path, body=payload, headers=headers)

        status, data = self._exchange(send, abortable)
        return self._result(status, data, auth, expect_json)

    def upload(self, path, fields, file_field, file_path, file_name, progress=None):
        """Stream a multipart upload (BA-UP-3); the parsed JSON answer.  Abortable."""
        body = MultipartBody(fields, file_field, file_path, file_name)
        headers = self._headers(True)

        def send(conn):
            conn.putrequest('POST', path, skip_accept_encoding=True)
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.putheader('Content-Type', body.content_type)
            conn.putheader('Content-Length', str(body.length))
            conn.endheaders()
            body.send(conn, self._cancel, progress)
            conn.sock.settimeout(UPLOAD_ANSWER_TIMEOUT)

        status, data = self._exchange(send, True)
        return self._result(status, data, True, True)

    # --- endpoints (BA-UP-4, BA-NET-5, BA-NET-7) ----------------------------

    def redeem(self, code, computer_name, client_version, blender_version):
        """``POST /api/client-pairing/redeem/`` (anonymous, not abortable: the code is used once)."""
        body = {
            'code': code, 'computer_name': computer_name, 'client_kind': 'blender',
            'client_version': client_version, 'blender_version': blender_version,
        }
        return self.call('POST', '/api/client-pairing/redeem/', body, auth=False, abortable=False)

    def me(self):
        """``GET /api/client-tokens/me/``."""
        return self.call('GET', '/api/client-tokens/me/')

    def forget_me(self):
        """``DELETE /api/client-tokens/me/`` (Disconnect)."""
        return self.call('DELETE', '/api/client-tokens/me/', expect_json=False)

    def projects(self):
        """``GET /api/projects/``."""
        return self.call('GET', '/api/projects/')

    def create_project(self, body):
        """``POST /api/projects/`` (not abortable)."""
        return self.call('POST', '/api/projects/', body, abortable=False)

    def upload_scene(self, project_id, name, file_path, file_name, progress=None, blend_path=None):
        """``POST /api/assets/`` (multipart: ``project``, ``name``, ``blend_path`` for a zip, ``blend_file``)."""
        fields = [('project', project_id), ('name', name)]
        if blend_path is not None:
            fields.append(('blend_path', blend_path))
        return self.upload('/api/assets/', fields, 'blend_file', file_path, file_name, progress)

    def create_job(self, body):
        """``POST /api/jobs/`` (not abortable)."""
        return self.call('POST', '/api/jobs/', body, abortable=False)

    def create_animation(self, body):
        """``POST /api/animations/`` (not abortable)."""
        return self.call('POST', '/api/animations/', body, abortable=False)
