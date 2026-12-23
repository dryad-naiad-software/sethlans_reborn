# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The credentials the upload check accepted a moment ago (issue #592).

A flood of made-up credentials uses up the check's lookup time
(``upload_refusals.LookupBudget``). A credential the check accepted less
than :data:`ACCEPTED_SECONDS` ago needs no lookup, so the uploads of a
working machine or person still get through.

It only spares the check that runs before a large body is read. Django
authenticates every request in full afterwards, so a credential revoked
within that time gets its body read, and is then refused.

Only accepted credentials are kept, and only as a keyed hash with a
secret made for this process: never the credential itself.
"""

from __future__ import annotations

import hmac
import os
import threading
import time

ACCEPTED_SECONDS = 60.0
MAX_ACCEPTED = 1024


class AcceptedCredentials:
    """At most ``size`` accepted credentials, each for ``seconds`` by ``clock`` (monotonic).

    The gate thread adds, the network thread asks; a lock guards the table.
    """

    def __init__(self, seconds: float = ACCEPTED_SECONDS, size: int = MAX_ACCEPTED, clock=time.monotonic):
        self.seconds, self.size, self.clock = seconds, size, clock
        self._secret = os.urandom(32)
        self._lock = threading.Lock()
        self._accepted_at = {}  # key -> time, oldest first

    def key(self, *parts: str) -> bytes:
        """The hash that stands for *parts* (the kind of credential, then its value)."""
        encoded = [part.encode('utf-8', 'surrogatepass') for part in parts]
        message = b''.join(b'%d:%s' % (len(part), part) for part in encoded)
        return hmac.digest(self._secret, message, 'sha256')

    def add(self, key: bytes, asked_at: float) -> None:
        """Remember *key* as accepted by a lookup that began at *asked_at*."""
        with self._lock:
            self._accepted_at.pop(key, None)
            while len(self._accepted_at) >= self.size:
                del self._accepted_at[next(iter(self._accepted_at))]
            self._accepted_at[key] = asked_at

    def has(self, key: bytes) -> bool:
        """True while *key* was accepted less than ``seconds`` ago."""
        with self._lock:
            accepted_at = self._accepted_at.get(key)
            if accepted_at is None:
                return False
            if self.clock() - accepted_at < self.seconds:
                return True
            del self._accepted_at[key]
            return False
