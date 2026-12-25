# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The address the manager's public HTTPS site listens on (issue #706).

``SETHLANS_MANAGER_HOST``, then ``[server] host`` of the settings file.
Unset, ``0.0.0.0`` or ``::`` means every address. Any other address limits
the manager's Caddy to it and to ``127.0.0.1``: the launcher's health checks,
the tray and the local worker reach the manager there.

Only a literal IPv4 or IPv6 address is accepted, and what goes into the
Caddyfile is that address written anew, never the text of the setting. An
IPv6 zone (``fe80::1%eth0``) is refused: ``ipaddress`` takes any text there.
Everything that cannot be used is a :class:`PublicHostError` naming the
setting, never a fallback to every address; so is a settings file that cannot
be read. The launcher and the container entrypoint read it here.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
from typing import Callable, Iterable, Tuple, Union

from shared import settings_file

logger = logging.getLogger(__name__)

HOST_ENV = "SETHLANS_MANAGER_HOST"
SETTING = "[server] host"
LOOPBACK = "127.0.0.1"
ADDRESS_WAIT_SECONDS = 30.0  # at sign-in the network may still be coming up
ADDRESS_POLL_SECONDS = 1.0
_CHOICES = "Set it to 0.0.0.0 (every address), 127.0.0.1 or an address of this computer."

Address = Union[ipaddress.IPv4Address, ipaddress.IPv6Address]


class PublicHostError(ValueError):
    """The configured address cannot be used; the text names the setting."""


class AddressMissingError(PublicHostError):
    """The configured address is not on this computer now."""


def configured_host(ini_path=None) -> str:
    """The setting as written (variable, then file), ``""`` when unset; ``OSError`` for an unreadable file."""
    return os.environ.get(HOST_ENV, "").strip() or settings_file.read_settings(ini_path).get(
        settings_file.SECTION_SERVER, settings_file.KEY_SERVER_HOST, fallback="",
    ).strip()


def parse_address(text: str) -> Address:
    """The literal IP address ``text``; ``ValueError`` for anything else, an IPv6 zone included."""
    address = ipaddress.ip_address(text)
    if getattr(address, "scope_id", None):
        raise ValueError(f"{text!r} has a zone")
    return getattr(address, "ipv4_mapped", None) or address


def _is_here(address: Address) -> bool:
    """True when this computer has ``address``: a socket can be bound to it (nothing listens)."""
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_STREAM) as sock:
            sock.bind((str(address), 0))
    except OSError:
        return False
    return True


def bind_addresses(ini_path=None) -> Tuple[str, ...]:
    """The addresses the public site listens on; empty for every address (module doc)."""
    try:
        raw = configured_host(ini_path)
    except OSError as exc:  # SettingsFileError is an OSError
        raise PublicHostError(f"{SETTING} could not be read: {exc}") from exc
    if not raw:
        return ()
    where = f"{HOST_ENV} (used instead of {SETTING})" if os.environ.get(HOST_ENV, "").strip() else SETTING
    try:
        address = parse_address(raw)
    except ValueError:
        raise PublicHostError(f"{where} is {raw[:60]!r}, which is not an IP address. {_CHOICES}") from None
    if address.is_unspecified:
        return ()
    if not _is_here(address):
        raise AddressMissingError(f"{where} is {address}, but this computer does not have that address now. {_CHOICES}")
    return tuple(dict.fromkeys((str(address), LOOPBACK)))


def wait_for_address(clock: Callable[[], float], wait: Callable[[float], object]) -> None:
    """Return once :func:`bind_addresses` works; its error when it cannot.

    Only a missing address is waited for, up to :data:`ADDRESS_WAIT_SECONDS`:
    a launcher that starts at sign-in can be earlier than the network.
    """
    deadline, told = clock() + ADDRESS_WAIT_SECONDS, False
    while True:
        try:
            bind_addresses()
            return
        except AddressMissingError as exc:
            if clock() >= deadline:
                raise
            if not told:
                logger.warning("Waiting up to %.0f s for the network: %s", ADDRESS_WAIT_SECONDS, exc)
                told = True
        wait(ADDRESS_POLL_SECONDS)


def bind_line(addresses: Iterable[str]) -> str:
    """The Caddyfile ``bind`` line for ``addresses``, each checked again; ``""`` for none."""
    checked = [str(parse_address(address)) for address in addresses]
    return " ".join(["bind", *checked]) if checked else ""


def checked_bind_line(line: str) -> str:
    """``line`` when it is exactly what :func:`bind_line` writes, else ``ValueError``."""
    if not isinstance(line, str) or bind_line(line.split()[1:]) != line:
        raise ValueError(f"public_bind must be a bind line of IP addresses, got {line!r}")
    return line
