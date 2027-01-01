# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's certificate: first contact and the pinned connection
(BA-NET-3, BA-NET-4).

- ``fetch_fingerprint``: connect with no certificate check, read the peer
  certificate, close.  No request is sent on that connection.
- ``open_pinned``: connect, then compare the peer certificate's SHA-256
  with the stored fingerprint (``hmac.compare_digest``) before any byte of
  a request is sent; a mismatch closes the socket and raises
  ``CertificateChanged``.  The pin is never replaced here.
- ``format_fingerprint``: the display form shared with the manager's
  Connect pages: upper case, 16 groups of 4, as 4 lines of 4 groups.

The TCP socket (before its connect) and the TLS socket (before its
handshake) are published to a ``SocketHolder``, so a cancel cuts the
connect, the handshake and the request at once (only the address lookup
cannot be cut).  ``http.client`` reads no proxy settings and follows no
redirects; nothing here sets a tunnel, and a pinned connection has
``auto_open`` off.  The fingerprint is the manager's own format: lowercase
hex SHA-256 of the DER certificate.
"""

import errno
import hashlib
import hmac
import http.client
import os
import re
import selectors
import socket
import ssl
import threading
import time

from .errors import Cancelled, CertificateChanged, NetworkError, clean_text

CONNECT_TIMEOUT = 10
READ_TIMEOUT = 60
FINGERPRINT_RE = re.compile(r"[0-9a-f]{64}")
# A connect waits in slices this long, checking cancel between them: a shutdown does not
# wake a blocked connect() on every OS (macOS answers ENOTCONN and keeps waiting).
CONNECT_SLICE = 0.1
# connect_ex() answers for a connect still in progress (WSAEWOULDBLOCK is 10035 on Windows).
_IN_PROGRESS = frozenset({errno.EINPROGRESS, errno.EWOULDBLOCK, errno.EALREADY, 10035})
# On Windows ``errno`` gives the WSA values (10051, 10065), as the connect reports them.
_UNREACHABLE = frozenset({errno.ENETUNREACH, errno.EHOSTUNREACH})


def make_context():
    """The TLS context of BA-NET-3: TLS 1.2 or newer, no chain or name check (the pin is the check)."""
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    return ctx


def fingerprint_of(der):
    """Lowercase hex SHA-256 of a DER certificate."""
    return hashlib.sha256(der).hexdigest()


def is_fingerprint(value):
    """``True`` for 64 lowercase hex characters."""
    return isinstance(value, str) and FINGERPRINT_RE.fullmatch(value) is not None


def format_fingerprint(fingerprint):
    """The 4 display lines of a fingerprint: ``ABCD EF01 ...``, 4 groups of 4 per line."""
    text = fingerprint.upper()
    groups = [text[i:i + 4] for i in range(0, len(text), 4)]
    return [' '.join(groups[i:i + 4]) for i in range(0, len(groups), 4)]


def network_reason(exc):
    """A short reason for a failed connection; never the request or its headers."""
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return "no answer in time"
    if isinstance(exc, ConnectionRefusedError):
        return "the connection was refused"
    if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError)):
        return "the connection was reset"
    if isinstance(exc, OSError) and exc.errno in _UNREACHABLE:
        return "the network or host is unreachable"
    if isinstance(exc, ssl.SSLError):
        return f"TLS error ({clean_text(exc.reason or exc.__class__.__name__, 80)})"
    if isinstance(exc, socket.gaierror):
        return "the host name was not found"
    if isinstance(exc, http.client.HTTPException):
        return f"a broken answer ({exc.__class__.__name__})"
    return clean_text(exc.strerror or exc.__class__.__name__, 120) if isinstance(exc, OSError) \
        else exc.__class__.__name__


def unreachable(host, port, exc):
    """The ``NetworkError`` for a connection to ``host:port`` that failed with ``exc``."""
    shown = f"[{host}]" if ':' in host else host
    return NetworkError(f"The manager at {shown}:{port} could not be reached: {network_reason(exc)}.")


class SocketHolder:
    """The socket a task is using now, so a cancel from another thread can cut it at once.

    ``abort`` uses the base ``socket.socket.shutdown`` (never
    ``SSLSocket.shutdown``, which drops the TLS state first, so a racing send
    could go out in clear text); on Windows it also closes the handle, since
    a shutdown there does not wake a blocked read.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._sock = None

    def publish(self, sock):
        with self._lock:
            self._sock = sock

    def clear(self):
        self.publish(None)

    def abort(self):
        with self._lock:
            sock = self._sock
        if sock is None:
            return
        try:
            socket.socket.shutdown(sock, socket.SHUT_RDWR)
        except OSError:
            pass
        if os.name == 'nt':
            try:
                socket.close(socket.socket.detach(sock))
            except OSError:
                pass


def _cancel_check(is_cancelled):
    if is_cancelled is not None and is_cancelled():
        raise Cancelled()


def _socket_error(code):
    """``OSError(code)`` (its usual subclass) with the system's text; ``os.strerror`` lacks Windows socket codes."""
    text = os.strerror(code)
    if os.name == 'nt' and text.lower().startswith('unknown error'):
        try:
            import ctypes
            text = ctypes.FormatError(code).strip()
        except (ImportError, AttributeError, OSError):
            text = errno.errorcode.get(code, f"socket error {code}")
    return OSError(code, text)


def _wait_writable(sock, seconds):
    """``True`` when the connect of ``sock`` finished (well or not) within ``seconds``.

    ``DefaultSelector`` (epoll, kqueue, poll) has no 1024-descriptor limit; on
    Windows it reports a failed connect as writable.  A closed socket is ``OSError``.
    """
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(sock, selectors.EVENT_WRITE)
            return bool(selector.select(seconds))
    except (OSError, ValueError, KeyError):
        raise OSError(errno.EBADF, "the connection was closed") from None


def _connect_in_slices(sock, address, timeout, is_cancelled):
    """Connect ``sock`` without blocking for long: wait in ``CONNECT_SLICE`` steps up to ``timeout``.

    ``Cancelled`` between slices when cancel is set; ``TimeoutError`` after
    ``timeout``; the connect's own error as ``OSError``.  The socket ends
    with ``timeout`` as its timeout.
    """
    sock.setblocking(False)
    code = sock.connect_ex(address)
    if code and code not in _IN_PROGRESS:
        raise _socket_error(code)
    deadline = time.monotonic() + timeout
    while code:
        _cancel_check(is_cancelled)
        left = deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError("timed out")
        if _wait_writable(sock, min(CONNECT_SLICE, left)):
            code = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
            if code:
                raise _socket_error(code)
            break
    sock.settimeout(timeout)


def _connect_tcp(host, port, timeout, holder, is_cancelled):
    """A TCP connection, as ``socket.create_connection`` makes it, but each socket is published first.

    Every address of ``host`` is tried in turn; the last ``OSError`` is
    raised when none connects.  ``Cancelled`` when cancel is set, checked
    before a connect starts and every ``CONNECT_SLICE`` while it waits.
    """
    last = None
    for family, kind, proto, _name, address in socket.getaddrinfo(host, port, 0, socket.SOCK_STREAM):
        sock = socket.socket(family, kind, proto)
        try:
            if holder is not None:
                holder.publish(sock)
            _cancel_check(is_cancelled)
            _connect_in_slices(sock, address, timeout, is_cancelled)
            return sock
        except OSError as exc:
            sock.close()
            last = exc
        except BaseException:
            sock.close()
            raise
    raise last if last is not None else OSError("no address found")


def _connect_tls(host, port, timeout, holder, is_cancelled):
    """A TCP connection and TLS handshake, both published to ``holder`` so a cancel can cut them."""
    sock = _connect_tcp(host, port, timeout, holder, is_cancelled)
    try:
        wrapped = make_context().wrap_socket(sock, server_hostname=host, do_handshake_on_connect=False)
    except BaseException:
        sock.close()
        raise
    if holder is not None:
        holder.publish(wrapped)
    try:
        if is_cancelled is not None and is_cancelled():
            raise Cancelled()
        wrapped.do_handshake()
    except BaseException:
        wrapped.close()
        raise
    return wrapped


def fetch_fingerprint(host, port, timeout=CONNECT_TIMEOUT, holder=None, is_cancelled=None):
    """The fingerprint of the certificate ``host:port`` presents (first contact, BA-NET-3).

    Nothing is sent on this connection.  ``holder`` (a ``SocketHolder``)
    lets a cancel cut the connect and the handshake.
    """
    try:
        sock = _connect_tls(host, port, timeout, holder, is_cancelled)
    except Cancelled:
        raise
    except OSError as exc:
        if is_cancelled is not None and is_cancelled():
            raise Cancelled() from None
        raise unreachable(host, port, exc) from None
    try:
        der = sock.getpeercert(binary_form=True)
    finally:
        if holder is not None:
            holder.clear()
        sock.close()
    if not der:
        raise NetworkError("The manager presented no certificate.")
    return fingerprint_of(der)


def open_pinned(host, port, fingerprint, connect_timeout=CONNECT_TIMEOUT, read_timeout=READ_TIMEOUT,
                holder=None, is_cancelled=None):
    """A connected ``HTTPSConnection`` whose peer certificate matches ``fingerprint`` (BA-NET-4).

    The check runs after the handshake and before anything is sent; on a
    mismatch the socket is closed and ``CertificateChanged`` is raised.
    After the check every read waits at most ``read_timeout`` seconds, and
    ``auto_open`` is off, so ``http.client`` can never open a second,
    unchecked connection.  With ``holder`` a cancel can cut the connect,
    the handshake and the request.
    """
    if not is_fingerprint(fingerprint):
        raise CertificateChanged()
    try:
        sock = _connect_tls(host, port, connect_timeout, holder, is_cancelled)
    except Cancelled:
        raise
    except OSError as exc:
        if is_cancelled is not None and is_cancelled():
            raise Cancelled() from None
        raise unreachable(host, port, exc) from None
    try:
        der = sock.getpeercert(binary_form=True)
        if not der or not hmac.compare_digest(fingerprint_of(der), fingerprint):
            raise CertificateChanged()
        sock.settimeout(read_timeout)
    except BaseException:
        sock.close()
        raise
    conn = http.client.HTTPSConnection(host, port, timeout=connect_timeout, context=make_context())
    conn.sock = sock
    conn.auto_open = 0
    return conn
