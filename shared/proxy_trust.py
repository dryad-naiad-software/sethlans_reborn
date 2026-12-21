# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which requests really came through the manager's Caddy (issue #420).

The manager's Waitress listens on loopback, so any program on the host can
talk to it directly and send whatever ``X-Forwarded-For`` it likes. Caddy
is the one front door: the launcher (or the container entrypoint) makes one
random secret per start, puts it in the environment of Caddy and of the
manager, and Caddy sets it on every proxied request in
:data:`SECRET_HEADER` (``header_up`` replaces a client's own copy). The
manager believes the forwarded client address only when the header matches
(:func:`is_trusted`). With no secret in the environment (the manager run
from source, tests) no forwarded header is ever believed.

The launcher gives the secret only to Caddy and to the manager (never to the
worker, the tray or their children), and checks that the process listening
on the manager's port is the manager it started before Caddy starts
(``launcher.waitress_ready``): the secret is never sent to a listener.

The same holds for the two other loopback listeners behind a Caddy (issue
#561): the setup-mode server (the launcher gives its start the secret) and
the worker page (the worker makes its own secret per start and gives it to
its Caddy; ``sethlans_worker_agent.web_ui.proxy_secret``). Each picks its
client address with :func:`client_address`.
"""

from __future__ import annotations

import hmac
import os
import secrets
from typing import Mapping, MutableMapping, Optional

SECRET_ENV = "SETHLANS_PROXY_SECRET"
SECRET_HEADER = "X-Sethlans-Proxy-Secret"
SECRET_META_KEY = "HTTP_X_SETHLANS_PROXY_SECRET"


def ensure_secret(environ: Optional[MutableMapping[str, str]] = None) -> str:
    """The start's secret from ``environ`` (default ``os.environ``); made when missing."""
    environ = os.environ if environ is None else environ
    secret = environ.get(SECRET_ENV, "")
    if not secret:
        secret = secrets.token_urlsafe(32)
        environ[SECRET_ENV] = secret
    return secret


def new_secret(environ: Optional[MutableMapping[str, str]] = None) -> str:
    """A fresh secret in ``environ`` (default ``os.environ``), whatever it held before."""
    environ = os.environ if environ is None else environ
    environ.pop(SECRET_ENV, None)
    return ensure_secret(environ)


def configured_secret() -> str:
    """The secret this process was started with, or an empty string."""
    return os.environ.get(SECRET_ENV, "")


def is_trusted(presented: Optional[str], secret: Optional[str] = None) -> bool:
    """True when ``presented`` equals the configured secret; never true with no secret."""
    secret = configured_secret() if secret is None else secret
    if not secret or not presented:
        return False
    return hmac.compare_digest(presented.encode("utf-8"), secret.encode("utf-8"))


def client_address(meta: Mapping[str, str], secret: Optional[str] = None) -> str:
    """The client address of a WSGI request (``environ`` or Django's ``META``).

    The last ``X-Forwarded-For`` entry (the address Caddy saw) counts only on a
    request that carries the secret header matching ``secret`` (default: this
    process's own); every other request is known by ``REMOTE_ADDR``. An empty
    string is returned when neither is present.
    """
    forwarded = meta.get("HTTP_X_FORWARDED_FOR")
    if forwarded and is_trusted(meta.get(SECRET_META_KEY), secret):
        return forwarded.split(",")[-1].strip()
    return meta.get("REMOTE_ADDR", "")
