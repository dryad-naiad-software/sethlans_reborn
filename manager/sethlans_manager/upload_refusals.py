# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What the upload gate of ``upload_auth`` answers, and the time it may spend
looking credentials up (issue #270).

The errors are Waitress errors with the manager's JSON shape
(``{"code", "detail"}``). :class:`LookupBudget` caps the database time a
flood of made-up credentials can cost: within one window of a second,
lookups that have used 50 ms are followed by no more until the window
ends. Credentials accepted a moment ago need no lookup (``upload_accepted``).
"""

from __future__ import annotations

import json
import time
from contextlib import contextmanager

from waitress.utilities import Error

LOOKUP_SECONDS = 0.05
WINDOW_SECONDS = 1.0


class GateError(Error):
    """A refusal of the upload gate: JSON ``{"code", "detail"}``."""

    error_code = ''

    def __init__(self, detail: str, headers=()):
        super().__init__(detail)
        self.extra_headers = list(headers)

    def to_response(self, ident=None):
        body = json.dumps({'code': self.error_code, 'detail': self.body}).encode('utf-8')
        headers = [('Content-Type', 'application/json'), *self.extra_headers]
        return f"{self.code} {self.reason}", headers, body


class Unauthorized(GateError):
    code = 401
    reason = "Unauthorized"
    error_code = 'upload_auth_required'


class Forbidden(GateError):
    code = 403
    reason = "Forbidden"
    error_code = 'upload_not_allowed'


class ServiceUnavailable(GateError):
    code = 503
    reason = "Service Unavailable"
    error_code = 'upload_auth_unavailable'


class InsufficientStorage(GateError):
    code = 507
    reason = "Insufficient Storage"
    error_code = 'disk_full'


def too_busy():
    """The answer when a credential cannot be looked up now: the time is used up,
    too many checks wait, or this one waited too long (issue #592)."""
    return ServiceUnavailable("Too many uploads to check just now. Try again.", [('Retry-After', '1')])


class OverBudget(Exception):
    """The window's lookup time is used up."""


class LookupBudget:
    """At most ``seconds`` of lookups per ``window``, by ``clock`` (monotonic).

    Used by one thread only (the listener's gate thread). A lookup that
    uses up the budget starts the window again at its end, so even a very
    slow one is followed by a full window without lookups.
    """

    def __init__(self, seconds: float = LOOKUP_SECONDS, window: float = WINDOW_SECONDS, clock=time.monotonic):
        self.seconds, self.window, self.clock = seconds, window, clock
        self._start = None
        self._spent = 0.0

    @contextmanager
    def charge(self):
        """Time the block as one lookup.

        Raises:
            OverBudget: before the block runs, when the window's time is used up.
        """
        began = self.clock()
        if self._start is None or began - self._start >= self.window:
            self._start, self._spent = began, 0.0
        if self._spent >= self.seconds:
            raise OverBudget()
        try:
            yield
        finally:
            ended = self.clock()
            self._spent += ended - began
            if self._spent >= self.seconds:
                self._start = ended
