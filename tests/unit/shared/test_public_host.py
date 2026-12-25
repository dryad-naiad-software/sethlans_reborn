# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.public_host``: where the manager's public HTTPS site listens (issue #706)."""

import pytest

from shared import public_host

LAN = "192.0.2.5"


@pytest.fixture
def ini(tmp_path, monkeypatch):
    monkeypatch.delenv(public_host.HOST_ENV, raising=False)
    path = tmp_path / "sethlans.ini"
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(path))
    return path


@pytest.fixture
def here(mocker):
    """Whether this computer has the configured address."""
    return mocker.patch.object(public_host, "_is_here", return_value=True)


def _host(ini, value):
    ini.write_text(f"[server]\nhost = {value}\n", encoding="utf-8")


@pytest.mark.parametrize("value, expected", [
    pytest.param(None, (), id="missing"),
    pytest.param("0.0.0.0", (), id="every-ipv4"),
    pytest.param("::", (), id="every-ipv6"),
    pytest.param("127.0.0.1", ("127.0.0.1",), id="loopback-only"),
    pytest.param(LAN, (LAN, "127.0.0.1"), id="one-address-and-loopback"),
    pytest.param("2001:DB8::5", ("2001:db8::5", "127.0.0.1"), id="ipv6"),
])
def test_the_addresses_follow_server_host(ini, here, value, expected):
    """#706: every address only when nothing or the any-address is set; a given address keeps loopback too."""
    if value is not None:
        _host(ini, value)
    assert public_host.bind_addresses() == expected


@pytest.mark.parametrize("value", [
    pytest.param("manager.example", id="host-name"),
    pytest.param("192.0.2.5 0.0.0.0", id="two-addresses"),
    pytest.param("fe80::1%x}", id="zone-can-hold-any-text"),
])
def test_anything_but_one_ip_address_is_refused_by_name(ini, here, value):
    """#706: no other text reaches the Caddyfile or widens the site; the error names the setting."""
    _host(ini, value)
    with pytest.raises(public_host.PublicHostError, match=r"^\[server\] host is .* not an IP address"):
        public_host.bind_addresses()


def test_the_variable_wins_and_is_named(ini, here, monkeypatch):
    """#706: ``SETHLANS_MANAGER_HOST`` overrides the file, and an error says so."""
    _host(ini, LAN)
    monkeypatch.setenv(public_host.HOST_ENV, "manager")
    with pytest.raises(public_host.PublicHostError, match=r"^SETHLANS_MANAGER_HOST \(used instead of \[server\] host\)"):
        public_host.bind_addresses()


def test_an_address_of_another_computer_is_missing_here(ini):
    """#706: an address this computer lost is an error, not every address (a real bind: TEST-NET-1 is nobody's)."""
    _host(ini, LAN)
    with pytest.raises(public_host.AddressMissingError, match=rf"\[server\] host is {LAN}, but this computer"):
        public_host.bind_addresses()


def test_an_unreadable_settings_file_is_not_every_address(ini):
    """#706: with the file unreadable the limit is unknown, so nothing is opened."""
    ini.write_text("not an ini file\n", encoding="utf-8")
    with pytest.raises(public_host.PublicHostError, match=r"\[server\] host could not be read"):
        public_host.bind_addresses()


class _Clock:
    """A clock that moves only when ``wait`` is called."""

    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds


def test_a_late_network_is_waited_for(ini, here):
    """#706: a launcher that starts at sign-in before the network has its address does not fail."""
    _host(ini, LAN)
    here.side_effect = [False, False, True]
    clock = _Clock()
    public_host.wait_for_address(clock, clock.wait)
    assert clock.now == 2 * public_host.ADDRESS_POLL_SECONDS


def test_the_wait_for_an_address_ends(ini, here):
    """#706: an address that stays away is the clear error after the limit."""
    _host(ini, LAN)
    here.return_value = False
    clock = _Clock()
    with pytest.raises(public_host.AddressMissingError):
        public_host.wait_for_address(clock, clock.wait)
    assert clock.now == public_host.ADDRESS_WAIT_SECONDS


def test_a_bad_value_is_not_waited_for(ini, here):
    """#706: waiting cannot help a value that is not an address."""
    _host(ini, "manager")
    clock = _Clock()
    with pytest.raises(public_host.PublicHostError):
        public_host.wait_for_address(clock, clock.wait)
    assert clock.now == 0.0


@pytest.mark.parametrize("line", ["bind", "bind manager", "bind 192.0.2.5\n}", "respond 192.0.2.5", None])
def test_only_our_own_bind_line_is_rendered(line):
    """#706: the template refuses a line :func:`bind_line` would not write."""
    with pytest.raises(ValueError):
        public_host.checked_bind_line(line)
