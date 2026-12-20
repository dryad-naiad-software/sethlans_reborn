# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Redaction of secrets from the log tails the launcher loop harness prints on a failure (#468).

The product's logs are not meant to hold tokens, enrollment keys or passwords, but a debug-level
manager log can echo a request or a setting, so every tail goes through :func:`redact` before it is
printed. Redaction is by value shape (client tokens, ``Bearer``/``Token`` credentials, a bare
16-character Crockford enrollment key) and by name (``key=value`` or ``"key": "value"`` for secret-like names).
"""
import re

MASK = "[redacted]"

# A value stays on its own line (``[ \t]*``, no ``\s``), is never a word ending in ``Error`` or
# ``Exception`` (``invalid token: ConnectionRefusedError`` must keep its reason), and the name's prefix is
# bounded so a long unbroken line stays fast.
_NAMED = re.compile(
    r"""(?ix)
    (?P<name>[\w.-]{0,64}(?:token|password|passwd|secret|enrollment[_ -]?key|api[_ -]?key|verify[_ -]?code|authorization)
        [\w.-]{0,64}["']?[ \t]*[:=][ \t]*["']?)
    (?:(?:Bearer|Token|Basic)[ \t]+)?
    (?![^\s"',;}&]*(?:Error|Exception)(?:[\s"',;}&]|$))
    [^\s"',;}&]+
    """)
# A credential's value holds a digit, so prose after "Token" or "Bearer" is left alone.
_CREDENTIAL = re.compile(r"(?i)\b(Bearer|Token)[ \t]+(?=[A-Za-z0-9._~+/=-]*\d)[A-Za-z0-9._~+/=-]{8,}")
_CLIENT_TOKEN = re.compile(r"\bsbt_[A-Za-z0-9_-]+")
_CROCKFORD_KEY = re.compile(r"(?<![0-9A-Za-z-])(?:[0-9A-HJKMNP-TV-Z]{4}-?){3}[0-9A-HJKMNP-TV-Z]{4}(?![0-9A-Za-z-])")


def redact(text: str) -> str:
    """Return ``text`` with token, key, password and secret values replaced by ``[redacted]``."""
    text = _NAMED.sub(lambda match: match.group("name") + MASK, text)
    text = _CREDENTIAL.sub(lambda match: f"{match.group(1)} {MASK}", text)
    text = _CLIENT_TOKEN.sub(MASK, text)
    return _CROCKFORD_KEY.sub(MASK, text)
