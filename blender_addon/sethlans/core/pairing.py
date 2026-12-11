# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager address and pairing code rules (BA-NET-2, BA-NET-5).

- ``normalize_address``: ``https`` only, a host, a port 1-65535 (8080 when
  none is given), nothing else; stored as ``https://<host>:<port>``.
- ``normalize_code``: the manager's own code rule (BA-MGR-2): strip, upper
  case, drop ``-`` and spaces; ``I``, ``L``, ``O``, ``U`` refused, never
  substituted; exactly 8 Crockford base32 characters.
- ``computer_name``: the name sent at redeem, ``platform.node()`` cleaned and
  cut to 64 characters, or the caller's default name when empty.

The code is never logged or put in an error text.
"""

import ipaddress
import platform
import re

from .errors import AddonError, clean_text

DEFAULT_PORT = 8080
ADDRESS_TEXT = "Enter the manager's address, like https://192.0.2.10:8080."
CODE_TEXT = "Enter the 8-character code from the manager's {page} page."
CODE_AMBIGUOUS_TEXT = "The code never contains I, L, O or U."
COMPUTER_NAME_MAX = 64

CODE_RE = re.compile(r"[0-9A-HJKMNP-TV-Z]{8}")
AMBIGUOUS_CHARS = ('I', 'L', 'O', 'U')
_PORT_RE = re.compile(r"[0-9]{1,5}")
_LABEL_RE = re.compile(r"[A-Za-z0-9_]([A-Za-z0-9_-]{0,61}[A-Za-z0-9_])?")
_SCHEME = "https://"


class AddressError(AddonError):
    """The typed manager address breaks BA-NET-2."""

    def __init__(self):
        super().__init__(ADDRESS_TEXT)


class CodeError(AddonError):
    """The typed pairing code breaks the manager's code rule."""


def _host_ok(host):
    """``True`` for an IPv4 address, a bracket-free IPv6 address or a DNS name."""
    if not host or len(host) > 253:
        return False
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        labels = host.rstrip('.').split('.')
        # All-digit labels that are not an IPv4 address (``256.1.1.1``) are refused.
        if all(label.isdigit() for label in labels):
            return False
        return all(_LABEL_RE.fullmatch(label) for label in labels)
    return not getattr(address, 'scope_id', None)


def _split_netloc(netloc):
    """``(host, port text)`` of ``host``, ``host:port``, ``[v6]`` or ``[v6]:port``; ``None`` when malformed."""
    if netloc.startswith('['):
        end = netloc.find(']')
        if end < 0:
            return None
        host, rest = netloc[1:end], netloc[end + 1:]
        if ':' not in host or (rest and not rest.startswith(':')):
            return None
        return host, rest[1:] if rest else None
    host, sep, port = netloc.rpartition(':')
    if not sep:
        return netloc, None
    if ':' in host:
        return None
    return host, port


def normalize_address(text):
    """Return ``https://<host>:<port>`` for a typed address, or raise ``AddressError`` (BA-NET-2)."""
    if not isinstance(text, str):
        raise AddressError()
    text = text.strip()
    if not text[:len(_SCHEME)].lower() == _SCHEME:
        raise AddressError()
    rest = text[len(_SCHEME):]
    if any(ch in rest for ch in '?#@\\') or any(ch.isspace() for ch in rest):
        raise AddressError()
    netloc, slash, path = rest.partition('/')
    if slash and path:
        raise AddressError()
    parts = _split_netloc(netloc)
    if parts is None:
        raise AddressError()
    host, port_text = parts
    if port_text is None:
        port = DEFAULT_PORT
    elif _PORT_RE.fullmatch(port_text) and 1 <= int(port_text) <= 65535:
        port = int(port_text)
    else:
        raise AddressError()
    if not _host_ok(host):
        raise AddressError()
    host = host.lower()
    shown = f"[{host}]" if ':' in host else host
    return f"{_SCHEME}{shown}:{port}"


def host_port(manager_url):
    """``(host, port)`` of a normalised address; an IPv6 host comes without brackets."""
    netloc = manager_url[len(_SCHEME):]
    host, port = _split_netloc(netloc)
    return host, int(port)


def normalize_code(raw, *, page):
    """The canonical 8-character code, or raise ``CodeError`` (BA-MGR-2's rule).

    ``page`` names the manager page that issues the code; the caller passes it.
    """
    if not isinstance(raw, str):
        raise CodeError(CODE_TEXT.format(page=page))
    code = raw.strip().upper().replace('-', '').replace(' ', '')
    if any(ch in code for ch in AMBIGUOUS_CHARS):
        raise CodeError(CODE_AMBIGUOUS_TEXT)
    if not CODE_RE.fullmatch(code):
        raise CodeError(CODE_TEXT.format(page=page))
    return code


def computer_name(node=None, *, default):
    """This computer's name for the manager's list: cleaned, at most 64 characters, ``default`` when empty."""
    raw = platform.node() if node is None else node
    name = clean_text(raw or '', max_chars=COMPUTER_NAME_MAX)
    return name or clean_text(default, max_chars=COMPUTER_NAME_MAX) or "Sethlans"
