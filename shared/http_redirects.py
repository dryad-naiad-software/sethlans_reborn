# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Streamed GETs that follow redirects themselves and never read a 3xx body (#590).

``requests`` reads and decodes the whole body of every 3xx it sees, even with
``stream=True`` and ``allow_redirects=False`` (``Session.send`` builds
``Response.next`` through ``resolve_redirects``, which reads ``resp.content``),
so ``Session.get`` / ``requests.get`` are not used: each request goes through
the session's transport adapter. Bodies are asked for uncompressed
(``Accept-Encoding: identity``), so a caller's byte cap counts the bytes that
reach memory or disk. Standard library and ``requests`` only.
"""
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit

import requests

IDENTITY_HEADERS = {"Accept-Encoding": "identity"}
REDIRECT_STATUSES = frozenset((301, 302, 303, 307, 308))
MAX_REDIRECTS = 10


class RedirectRefused(requests.exceptions.RequestException):
    """A ``Location`` that is not followed; ``reason`` is a short text."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def send_without_redirects(session, url: str, timeout, headers=None, keep_auth: bool = True):
    """One streamed GET of ``url`` through the session's transport adapter; no redirect is followed.

    The same steps as ``Session.request`` (session headers, environment proxies
    and CA bundle, mounted adapter) without ``Session.send``. ``headers`` are
    sent on top of the session's; ``Accept-Encoding: identity`` always wins.
    ``keep_auth=False`` drops ``Authorization``. A 3xx is returned unread;
    requests exceptions propagate. The body is not read yet; the response is
    the caller's to close.
    """
    request = requests.Request("GET", url, headers={**(headers or {}), **IDENTITY_HEADERS})
    prepared = session.prepare_request(request)
    if not keep_auth:
        prepared.headers.pop("Authorization", None)
    settings = session.merge_environment_settings(prepared.url, {}, True, None, None)  # stream=True
    return session.get_adapter(prepared.url).send(prepared, timeout=timeout, **settings)


def _redirect_target(current: str, location: str) -> str:
    """The URL ``location`` points to from ``current``; HTTPS may not be left."""
    try:
        target = urljoin(current, location)
        parts = urlsplit(target)
        scheme = parts.scheme
        parts.port  # noqa: B018 - raises ValueError for a bad port
    except ValueError:  # e.g. a bad IPv6 host or port
        raise RedirectRefused("bad redirect") from None
    if scheme != "https" and urlsplit(current).scheme == "https":
        raise RedirectRefused("redirected to non-HTTPS")
    return target


def follow_redirects(session, url: str, timeout, max_redirects: int = MAX_REDIRECTS):
    """GET ``url``, following 301, 302, 303, 307 and 308 with ``Location``; return the final response.

    Every 3xx followed (or refused) is closed without reading its body. As in
    ``requests``, ``Authorization`` is not sent on once a redirect changes the
    host. Raises ``TooManyRedirects`` past ``max_redirects``,
    ``RedirectRefused`` for a bad or non-HTTPS target, and whatever the
    transport raises. The final response's status is not checked here.
    """
    current, followed, keep_auth = url, 0, True
    while True:
        response = send_without_redirects(session, current, timeout, keep_auth=keep_auth)
        location = response.headers.get("Location") if response.status_code in REDIRECT_STATUSES else None
        if not location:
            return response
        response.close()  # its body is never read
        if followed == max_redirects:
            raise requests.exceptions.TooManyRedirects(f"more than {max_redirects} redirects")
        target = _redirect_target(current, location)
        if keep_auth and session.should_strip_auth(current, target):
            keep_auth = False
        current = target
        followed += 1


def is_identity_encoded(response) -> bool:
    """False when the body is compressed."""
    return response.headers.get("Content-Encoding", "identity").strip().lower() in ("", "identity")


@contextmanager
def open_download(url: str, timeout, session=None):
    """The final, successful, uncompressed response of a GET of ``url``; closed on exit.

    ``session`` None means a session of its own. Raises ``requests``
    exceptions: ``HTTPError`` (with ``response``) for a 3xx that cannot be
    followed, 4xx or 5xx, ``ContentDecodingError`` for a compressed answer,
    and those of :func:`follow_redirects`.
    """
    own = session is None
    session = requests.Session() if own else session
    try:
        response = follow_redirects(session, url, timeout)
        try:
            if 300 <= response.status_code < 400:
                raise requests.exceptions.HTTPError(f"HTTP {response.status_code}", response=response)
            response.raise_for_status()
            if not is_identity_encoded(response):
                raise requests.exceptions.ContentDecodingError("compressed response", response=response)
            yield response
        finally:
            response.close()
    finally:
        if own:
            session.close()
