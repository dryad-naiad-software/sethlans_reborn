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
"""

from __future__ import annotations

import hmac
import os
import secrets
from typing import MutableMapping, Optional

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
