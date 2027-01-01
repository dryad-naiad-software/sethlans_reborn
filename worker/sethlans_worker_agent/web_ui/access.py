# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Who may see what the worker page shows.

Job names, program output, the machine's name, its cards and its addresses
go only to somebody with the page password, or to a request from this same
computer (the tray and a browser on it have no password). Everybody else
gets :func:`status.get_public_snapshot`.

"This same computer" (:func:`from_this_computer`) has to be proven; anything
missing or odd means "another computer":

* The request carries the per-start secret, so it came through this worker's
  own Caddy. The socket address says nothing: Caddy connects from loopback for
  every visitor, and so would a Caddy left over from an earlier start.
* The address Caddy saw (the last ``X-Forwarded-For`` entry) is a loopback
  one, IPv4 or IPv6. Caddy drops a list the visitor sent, and no packet from
  the network arrives with a loopback address.
* The page was asked for by a loopback name (``localhost``, ``127.0.0.1``,
  ``[::1]``), so a site that points its own name at this computer gets nothing.

A computer that opens its own page by its LAN name or address is therefore
"another computer" and needs the password.
"""
import ipaddress

from sethlans_worker_agent.web_ui import auth, proxy_secret
from shared import proxy_trust
from shared.loopback_https import is_loopback_url

PASSWORD_NEEDED = 'password_needed'
PASSWORD_NEEDED_TEXT = "Enter the page password to see what this machine is working on."


def _is_loopback(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_loopback
    except ValueError:
        return False


def _asked_by_loopback_name(environ: dict) -> bool:
    try:
        return is_loopback_url(f"https://{environ.get('HTTP_HOST', '')}")
    except ValueError:
        return False


def from_this_computer(environ: dict) -> bool:
    """True only for a request proven to come from a program on this computer (module doc)."""
    if not proxy_trust.is_trusted(environ.get(proxy_trust.SECRET_META_KEY), proxy_secret.current()):
        return False
    forwarded = environ.get('HTTP_X_FORWARDED_FOR', '')  # without it client_address() would give Caddy's own address
    return bool(forwarded) and _is_loopback(proxy_secret.client_address(environ)) and _asked_by_loopback_name(environ)


def check(environ: dict) -> str:
    """``auth.OK`` when the visitor may see everything, ``PASSWORD_NEEDED`` when no password came, else the
    outcome of ``auth.check_bearer``. A request without a password is not a wrong guess and is not counted."""
    if from_this_computer(environ):
        return auth.OK
    if not environ.get('HTTP_AUTHORIZATION'):
        return PASSWORD_NEEDED
    return auth.check_bearer(environ)
