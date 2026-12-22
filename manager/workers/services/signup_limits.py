# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The sign-up limits (UR-SI-5): per address 30 attempts and 5 new accounts an hour (an IPv6
address counts by its /64), 50 new accounts an hour on the whole farm.

Held in memory, so they restart with the manager (accepted). The cap of 100 pending
accounts at once is a database count, made where the account is inserted.
"""
import ipaddress

from ..rate_limiter import InMemoryRateLimiter

HOUR = 3600
ATTEMPTS_PER_ADDRESS = 30
ACCOUNTS_PER_ADDRESS = 5
ACCOUNTS_PER_FARM = 50
MAX_PENDING = 100
FARM_KEY = 'farm'

attempts_by_address = InMemoryRateLimiter(max_attempts=ATTEMPTS_PER_ADDRESS, window_seconds=HOUR)
accounts_by_address = InMemoryRateLimiter(max_attempts=ACCOUNTS_PER_ADDRESS, window_seconds=HOUR)
accounts_on_farm = InMemoryRateLimiter(max_attempts=ACCOUNTS_PER_FARM, window_seconds=HOUR)


def address_key(address: str) -> str:
    """The address as the limits count it: an IPv6 address by its /64, anything else as given."""
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return address
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if isinstance(ip, ipaddress.IPv6Address):
        return str(ipaddress.ip_network(f'{ip}/64', strict=False))
    return str(ip)


def reset() -> None:
    """Clear every limit (tests)."""
    for limiter in (attempts_by_address, accounts_by_address, accounts_on_farm):
        limiter.clear()
