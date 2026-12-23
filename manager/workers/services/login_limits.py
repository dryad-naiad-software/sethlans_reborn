# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The sign-in limits (UR-SI-1): per address 10 attempts in 5 minutes, per username and
address 10, per username across the farm 100, so one address cannot lock an account
out for the others. An IPv6 address counts by its /64 (``shared.address_key``).

Held in memory, so they restart with the manager (accepted). Every attempt counts
before any password is hashed; a right password takes back that one attempt, so the
counts hold failures only (several people can share one address). An address over its
limit records nothing more.
"""
from shared.address_key import address_key

from ..account_names import username_key
from ..rate_limiter import InMemoryRateLimiter

MAX_ATTEMPTS = 10
MAX_PER_USERNAME = 100
WINDOW_SECONDS = 300

by_address = InMemoryRateLimiter(max_attempts=MAX_ATTEMPTS, window_seconds=WINDOW_SECONDS)
by_pair = InMemoryRateLimiter(max_attempts=MAX_ATTEMPTS, window_seconds=WINDOW_SECONDS)
by_username = InMemoryRateLimiter(max_attempts=MAX_PER_USERNAME, window_seconds=WINDOW_SECONDS)
by_password_account = InMemoryRateLimiter(max_attempts=MAX_ATTEMPTS, window_seconds=WINDOW_SECONDS)


def _name_key(username) -> str:
    return username_key(username.strip()) if isinstance(username, str) else ''


def _pair_key(address: str, username) -> str:
    return f'{_name_key(username)}\n{address}'


class Attempt:
    """One counted attempt: ``blocked`` when a limit was over; ``release()`` takes it back from the counts."""

    def __init__(self, blocked: bool, marks=()):
        self.blocked = blocked
        self._marks = marks

    def release(self) -> None:
        """A right password: remove exactly this attempt (not earlier ones) from every count it was added to."""
        for limiter, key, started in self._marks:
            limiter.release(key, started)


def record_and_check(address: str, username) -> Attempt:
    """Count one attempt. A blocked address stops before the pair and name counts."""
    address = address_key(address)
    blocked, started = by_address.check_and_record_window(address)
    marks = [(by_address, address, started)]
    if blocked:
        return Attempt(True, marks)
    pair, pair_started = by_pair.check_and_record_window(_pair_key(address, username))
    name, name_started = by_username.check_and_record_window(_name_key(username))
    marks += [(by_pair, _pair_key(address, username), pair_started),
              (by_username, _name_key(username), name_started)]
    return Attempt(pair or name, marks)


def reset() -> None:
    """Clear every limit (tests)."""
    for limiter in (by_address, by_pair, by_username, by_password_account):
        limiter.clear()
