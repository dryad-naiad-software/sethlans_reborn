# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.address_key``: what a per-address limit counts under (issue #336, UR-SI-5)."""
import pytest

from shared.address_key import address_key


@pytest.mark.parametrize('first, second, same', [
    ('2001:db8:1:2::1', '2001:db8:1:2:ffff:ffff:ffff:ffff', True),
    ('2001:db8:1:2::1', '2001:db8:1:3::1', False),
    ('192.0.2.7', '::ffff:192.0.2.7', True),
    ('192.0.2.7', '192.0.2.8', False),
    ('::ffff:192.0.2.7', '::ffff:192.0.2.8', False),
], ids=['one-64', 'two-64s', 'ipv4-mapped', 'two-ipv4', 'two-mapped'])
def test_addresses_share_a_key_only_within_a_64(first, second, same):
    """Issue #336: IPv6 by /64, IPv4 (also IPv4-mapped) per address."""
    assert (address_key(first) == address_key(second)) is same


@pytest.mark.parametrize('address', ['fe80::1%eth0', 'fe80::1%12'], ids=['named-zone', 'numbered-zone'])
def test_a_zone_id_does_not_change_the_key(address):
    """Issue #336: a link-local client counts by fe80::/64, whatever its zone id."""
    assert address_key(address) == 'fe80::/64'


def test_text_that_is_no_address_is_its_own_key():
    """Issue #336: the worker page's 'unknown' client is counted as given."""
    assert address_key('unknown') == 'unknown'
