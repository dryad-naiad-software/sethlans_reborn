# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker page's per-start proxy secret (issue #561).

The page's Waitress listens on loopback, so any program on the host can talk
to it directly and send whatever ``X-Forwarded-For`` it likes. The worker
makes one random secret each time its Waitress has bound the upstream port
(:func:`start_new`) and gives it to its own Caddy only, as an environment
value of that child (``agent_caddy``); Caddy sets it on every proxied
request in ``X-Sethlans-Proxy-Secret`` (``header_up`` replaces a client's
copy). The page believes the forwarded client address only on a request
that carries it (``shared.proxy_trust.client_address``).

The secret is kept here, never in ``os.environ``, so Blender, Unreal, FFmpeg
and the other children of the worker do not inherit it. Until the Waitress
has bound, and after it stops, the secret is empty: no forwarded address is
believed, and Caddy is given nothing to send to a listener that is not ours.
"""

from shared import proxy_trust

_secret = ""


def start_new() -> str:
    """Make a fresh secret (replacing any earlier one) and return it."""
    global _secret
    _secret = proxy_trust.new_secret({})
    return _secret


def current() -> str:
    """The secret of this start, or an empty string when there is none."""
    return _secret


def clear() -> None:
    """Forget the secret (the page stopped)."""
    global _secret
    _secret = ""


def client_address(environ: dict) -> str:
    """The request's client address under this start's secret (module doc)."""
    return proxy_trust.client_address(environ, _secret)
