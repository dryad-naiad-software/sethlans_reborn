# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The request rules (BA-NET-8) of the pinned client, shared by every editor client.

Every request opens its own pinned connection (``tls_client.open_pinned``),
so the certificate is checked before any byte is sent, and closes it after
the answer.  Rules:

- 10 s to connect, 60 s per read; uploads and forms wait longer for their
  answer, since the manager reads what it was sent before it answers.
- No redirect is followed: any 3xx is an error.
- JSON answers are read up to 1 MiB (more is an error); only
  ``application/json`` bodies are parsed.
- Error text: ``detail``, else the first field error (``"<field>: <message>"``),
  else ``"HTTP <status>"``; cleaned by ``errors.clean_text``.
- 401 on a token call raises ``TokenRevoked``.

The token travels only in the ``Authorization`` header and is never put in
an error text.  ``abort()`` (from another thread) cuts the open socket, so a
cancel never waits for a slow manager.  Requests that create a record
(``call(..., abortable=False)``, ``form``) are not abortable:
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


def upload_broken(_host, _port, exc):
    """The ``NetworkError`` for an upload whose open connection failed with ``exc``: the manager was reached."""
    reason = tls_client.network_reason(exc)
    return NetworkError(f"The connection to the manager broke during the upload: {reason}. Try again.")


class PinnedClient:
    """Pinned JSON calls to one manager; ``token`` is ``None`` for the anonymous redeem."""

    user_agent = "sethlans-client"

    def __init__(self, manager_url, fingerprint, token=None, cancel_event=None):
        self.manager_url = manager_url
        self.host, self.port = host_port(manager_url)
        self._fingerprint = fingerprint
        self._token = token
        self._cancel = cancel_event
        self._holder = tls_client.SocketHolder()

    def __repr__(self):
        return f"{type(self).__name__}({self.manager_url!r})"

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
        headers = {'Accept': 'application/json', 'User-Agent': self.user_agent, 'Connection': 'close'}
        if auth:
            if not self._token:
                raise ApiError("Connect to a manager first.")
            headers['Authorization'] = f"Bearer {self._token}"
        return headers

    def _exchange(self, send, abortable, broken=tls_client.unreachable):
        """Open a pinned connection, run ``send(conn)``, read the answer; ``(status, data)``.

        Once cancel is set, any failure of an abortable request is
        ``Cancelled``.  A request that is not abortable is checked for
        cancel only before it is sent.  ``broken`` makes the error of a
        connection that fails after it was opened (``open_pinned`` makes its own).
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
                raise broken(self.host, self.port, exc) from None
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

    def _multipart_sender(self, path, body, cancel=None, progress=None):
        """The ``send(conn)`` of a multipart ``POST``: headers, the body, then the longer answer wait."""
        headers = self._headers(True)

        def send(conn):
            conn.putrequest('POST', path, skip_accept_encoding=True)
            for name, value in headers.items():
                conn.putheader(name, value)
            conn.putheader('Content-Type', body.content_type)
            conn.putheader('Content-Length', str(body.length))
            conn.endheaders()
            body.send(conn, cancel, progress)
            conn.sock.settimeout(UPLOAD_ANSWER_TIMEOUT)

        return send

    def upload(self, path, fields, file_field, file_path, file_name, progress=None):
        """Stream a multipart upload (BA-UP-3); the parsed JSON answer.  Abortable."""
        body = MultipartBody(fields, file_field, file_path, file_name)
        send = self._multipart_sender(path, body, self._cancel, progress)
        status, data = self._exchange(send, True, upload_broken)
        return self._result(status, data, True, True)

    def form(self, path, fields):
        """A multipart ``POST`` of text fields only; the parsed JSON answer.  Not abortable (it creates a record)."""
        send = self._multipart_sender(path, MultipartBody(fields))
        status, data = self._exchange(send, False)
        return self._result(status, data, True, True)
