# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker checks its page's loopback port before anything of the page starts (#610)."""

import pytest

from sethlans_worker_agent import agent, enrollment_start, tls_setup
from sethlans_worker_agent.web_ui import port_check

PORT = 9081
TEXT = f"The worker could not start: another program is using port {PORT} on this computer."


@pytest.fixture
def page_wait(mocker):
    mocker.patch.object(port_check.config, "UI_ENABLED", True)
    mocker.patch.object(port_check.config, "WAITRESS_UPSTREAM_PORT", PORT)
    mocker.patch.object(port_check.start_failure, "report")
    return mocker.patch.object(port_check.port_wait, "wait_until_free", return_value=None)


def test_a_free_port_lets_the_worker_go_on(page_wait, mocker):
    """#610: only the page's own loopback port is asked for, waiting on the shutdown event."""
    event = mocker.Mock()

    assert port_check.check_or_exit(event, clock=len) is True
    page_wait.assert_called_once_with((PORT,), len, event.wait)


def test_a_taken_port_is_a_reported_start_failure(page_wait, mocker):
    """#610: the launcher reads the reason from the reason file."""
    page_wait.return_value = PORT

    with pytest.raises(SystemExit) as caught:
        port_check.check_or_exit(mocker.Mock())

    assert caught.value.code == 1
    port_check.start_failure.report.assert_called_once_with(TEXT)


def test_a_shutdown_during_the_wait_is_no_failure(page_wait, mocker):
    """#610: a Quit while the port is waited for just stops."""
    page_wait.return_value = port_check.port_wait.INTERRUPTED

    assert port_check.check_or_exit(mocker.Mock()) is False
    port_check.start_failure.report.assert_not_called()


def test_a_disabled_page_binds_nothing_so_nothing_is_checked(page_wait, mocker):
    """#610: no port of its own, no check."""
    mocker.patch.object(port_check.config, "UI_ENABLED", False)

    assert port_check.check_or_exit(mocker.Mock()) is True
    page_wait.assert_not_called()


def test_the_check_comes_before_anything_of_the_page(mocker):
    """#610: no certificate, page or Caddy after a shutdown or failure in the check."""
    mocker.patch.object(agent.port_check, "check_or_exit", return_value=False)
    certificates = mocker.patch.object(tls_setup, "setup_certificates", return_value=("c", "k", "f"))
    server = mocker.patch.object(agent, "start_server")
    mocker.patch("sethlans_worker_agent.agent_caddy.build_caddy_supervisor")
    mocker.patch.object(agent.agent_shutdown, "set_caddy_supervisor")
    mocker.patch.object(enrollment_start, "wait_until_enrolled", return_value=enrollment_start.ENROLLED)

    assert agent._run_setup_phase() is False
    certificates.assert_not_called()
    server.assert_not_called()
