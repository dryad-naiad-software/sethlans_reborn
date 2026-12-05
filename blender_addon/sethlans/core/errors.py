# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Error types the core raises and the text rule of every message it shows
(BA-NET-8, BA-UP-6).

Every error the user may see is an ``AddonError`` whose ``text`` is ready to
show.  ``clean_text`` removes control, format (bidi, zero-width) and line or
paragraph separator characters and cuts the text to 300 characters.
``redact`` replaces secrets (the token, the pairing code) in a text, so an
unexpected exception never shows one.
"""

import unicodedata

TEXT_MAX_CHARS = 300
REMOVED_CATEGORIES = frozenset({'Cc', 'Cf', 'Zl', 'Zp'})

CANCELLED_TEXT = "Cancelled."
CERT_CHANGED_TEXT = "The manager's certificate changed. If that is expected, connect again with a new code."
REVOKED_TEXT = "This computer was disconnected by the manager. Connect again with a new code."


def clean_text(value, max_chars=TEXT_MAX_CHARS):
    """``value`` as text without control, bidi or separator characters, at most ``max_chars`` long."""
    if not isinstance(value, str):
        value = str(value)
    kept = ''.join(ch for ch in value if unicodedata.category(ch) not in REMOVED_CATEGORIES)
    return kept.strip()[:max_chars]


def redact(text, secrets):
    """``text`` with every non-empty secret of ``secrets`` replaced by ``***``."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, '***')
    return text


class AddonError(Exception):
    """An error with a text ready to show to the user."""

    def __init__(self, text):
        super().__init__(text)
        self.text = clean_text(text)


class NetworkError(AddonError):
    """The manager could not be reached, or the connection broke."""


class CertificateChanged(AddonError):
    """The manager's certificate does not match the pinned fingerprint (BA-NET-4)."""

    def __init__(self, text=CERT_CHANGED_TEXT):
        super().__init__(text)


class TokenRevoked(AddonError):
    """A token call answered 401: the manager no longer knows this computer (BA-NET-8)."""

    def __init__(self, text=REVOKED_TEXT):
        super().__init__(text)


class ApiError(AddonError):
    """The manager answered with an error status."""

    def __init__(self, text, status=None):
        super().__init__(text)
        self.status = status


class Cancelled(AddonError):
    """The user cancelled the running task."""

    def __init__(self, text=CANCELLED_TEXT):
        super().__init__(text)


class PackError(AddonError):
    """The packing child failed (BA-PK-1).

    ``log_tail`` (the child log's last lines, each already cleaned) follows
    the first line of ``text``, one line each.
    """

    def __init__(self, reason, log_tail=''):
        super().__init__(f"Packing failed: {reason}")
        if log_tail:
            self.text = f"{self.text}\n{log_tail}"


class StoreRefused(AddonError):
    """The add-on's user folder is not safe for the token (BA-NET-6)."""


class Blocked(AddonError):
    """A send stopped on pre-flight errors; ``findings`` holds them (BA-PF-1)."""

    def __init__(self, findings):
        errors = [f for f in findings if f.level == 'error']
        super().__init__(errors[0].text if errors else "The send was stopped.")
        self.findings = list(findings)
