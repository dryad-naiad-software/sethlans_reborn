# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.port_wait``: when a busy loopback port counts as taken (#610)."""

import pytest

from shared import port_wait


@pytest.fixture
def busy(mocker):
    """The set of busy ports; ``is_free_on_loopback`` asks it."""
    ports = set()
    mocker.patch.object(port_wait, "is_free_on_loopback", side_effect=lambda port: port not in ports)
    return ports


class _Clock:
    def __init__(self):
        self.now, self.on_wait = 100.0, lambda now: None

    def __call__(self):
        return self.now

    def wait(self, seconds):
        self.now += seconds
        assert self.now < 200.0, "the wait never ended"
        self.on_wait(self.now)
        return False


def test_a_port_is_taken_only_after_two_seconds_and_forgotten_once_free(busy):
    """#610: busy under 2 s is only busy; a port that was free in between starts over."""
    busy.add(8090)
    since = {}

    assert port_wait.check_ports((8090, 8088), since, 10.0) == (False, None)
    assert port_wait.check_ports((8090, 8088), since, 11.9) == (False, None)
    assert port_wait.check_ports((8090, 8088), since, 12.0) == (False, 8090)
    busy.clear()
    assert port_wait.check_ports((8090, 8088), since, 12.5) == (True, None)
    busy.add(8090)
    assert port_wait.check_ports((8090, 8088), since, 13.0) == (False, None)


@pytest.mark.parametrize("port", [0, -1, 70000])
def test_a_number_that_is_no_port_is_not_checked(busy, port):
    """#610: port 0 or an unusable setting never breaks or blocks the start."""
    busy.add(port)

    assert port_wait.check_ports((port,), {}, 0.0) == (True, None)
    port_wait.is_free_on_loopback.assert_not_called()


def test_the_wait_ends_when_the_port_frees_in_time(busy):
    """#610: an earlier process that is ending is waited out."""
    clock = _Clock()
    busy.add(8088)
    clock.on_wait = lambda now: now >= 101.0 and busy.clear()

    assert port_wait.wait_until_free((8090, 8088), clock, clock.wait) is None
    assert clock.now < 102.0


def test_the_wait_names_the_port_that_stays_busy(busy):
    """#610: after 2 s of checks the port is taken."""
    clock = _Clock()
    busy.add(8088)

    assert port_wait.wait_until_free((8090, 8088), clock, clock.wait) == 8088
    assert clock.now == pytest.approx(102.0)


def test_a_broken_off_wait_is_not_a_taken_port(busy):
    """#610: a shutdown during the wait is told apart from a taken port."""
    busy.add(8090)

    assert port_wait.wait_until_free((8090,), lambda: 0.0, lambda seconds: True) == port_wait.INTERRUPTED
