# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""SAN / NIC / expiry-warning tests for ``shared/cert_utils.py``.

Covers ``enumerate_sans``, ``_build_san_entries``, ``_collect_nic_addresses``
and ``check_cert_expiry_warning``. Cert-generation tests live in
``test_cert_utils_generation.py``; atomic-write tests in
``test_cert_utils_atomic_writes.py``.
"""
import logging
import socket
from ipaddress import IPv4Address
from unittest.mock import MagicMock

import pytest
from cryptography import x509

from shared.cert_utils import (
    _build_san_entries,
    _collect_nic_addresses,
    check_cert_expiry_warning,
    enumerate_sans,
)

from ._cert_utils_helpers import _quick_cert


class TestCheckCertExpiryWarning:
    """90 days or less is a warning (whole days, rounded down)."""

    @pytest.mark.parametrize('days_valid, warns', [(1, True), (30, True), (90, True), (91, True),
                                                   (92, False), (3650, False)])
    def test_warns_from_90_days_on(self, caplog, small_key, days_valid, warns):
        caplog.set_level(logging.WARNING)
        check_cert_expiry_warning(_quick_cert(small_key, days_valid=days_valid))
        assert any('expires in' in r.message for r in caplog.records) is warns


class TestBuildSanEntries:

    def test_builds_sorted_ip_and_dns_entries(self):
        sans = _build_san_entries({'192.168.1.2', '10.0.0.1'}, {'z-host', 'a-host'})
        assert [s.value for s in sans if isinstance(s, x509.IPAddress)] == [
            IPv4Address('10.0.0.1'), IPv4Address('192.168.1.2')]
        assert [s.value for s in sans if isinstance(s, x509.DNSName)] == ['a-host', 'z-host']

    def test_skips_invalid_ips(self):
        assert _build_san_entries({'not-an-ip'}, set()) == []


class TestEnumerateSans:

    def test_includes_localhost_and_loopback(self, mocker):
        mocker.patch(
            'shared.cert_utils._collect_nic_addresses',
            return_value=set(),
        )
        mocker.patch(
            'shared.cert_utils.socket.gethostname',
            return_value='myhost',
        )
        sans = enumerate_sans()
        ips = [str(s.value) for s in sans if isinstance(s, x509.IPAddress)]
        dns = [s.value for s in sans if isinstance(s, x509.DNSName)]
        assert '127.0.0.1' in ips
        assert 'localhost' in dns

    def test_includes_hostname_and_hostname_local(self, mocker):
        mocker.patch(
            'shared.cert_utils._collect_nic_addresses',
            return_value=set(),
        )
        mocker.patch(
            'shared.cert_utils.socket.gethostname',
            return_value='box',
        )
        sans = enumerate_sans()
        dns = [s.value for s in sans if isinstance(s, x509.DNSName)]
        assert 'box' in dns
        assert 'box.local' in dns

    def test_warns_no_routable_ips(self, mocker, caplog):
        mocker.patch(
            'shared.cert_utils._collect_nic_addresses',
            return_value=set(),
        )
        mocker.patch(
            'shared.cert_utils.socket.gethostname',
            return_value='h',
        )
        caplog.set_level(logging.WARNING)
        enumerate_sans()
        assert any(
            'No routable' in r.message for r in caplog.records
        )

    def test_a_network_address_is_included_and_gives_no_warning(self, mocker, caplog):
        mocker.patch('shared.cert_utils._collect_nic_addresses', return_value={'192.168.1.50'})
        mocker.patch('shared.cert_utils.socket.gethostname', return_value='host')
        caplog.set_level(logging.WARNING)
        sans = enumerate_sans()
        assert '192.168.1.50' in [str(s.value) for s in sans if isinstance(s, x509.IPAddress)]
        assert not any('No routable' in r.message for r in caplog.records)


class TestCollectNicAddresses:

    def test_returns_ipv4(self, mocker):
        addr = MagicMock(family=socket.AF_INET, address='10.0.0.1')
        mocker.patch(
            'shared.cert_utils.psutil.net_if_addrs',
            return_value={'eth0': [addr]},
        )
        assert '10.0.0.1' in _collect_nic_addresses()

    def test_takes_ipv6_but_no_link_local_address_and_no_other_family(self, mocker):
        addresses = [
            MagicMock(family=socket.AF_INET6, address='fe80::1%eth0'),
            MagicMock(family=socket.AF_INET6, address='2001:db8::1'),
            MagicMock(family=-1, address='00-11-22-33-44-55'),
        ]
        mocker.patch('shared.cert_utils.psutil.net_if_addrs', return_value={'eth0': addresses})
        assert _collect_nic_addresses() == {'2001:db8::1'}

    def test_empty_interfaces(self, mocker):
        mocker.patch(
            'shared.cert_utils.psutil.net_if_addrs',
            return_value={},
        )
        assert _collect_nic_addresses() == set()
