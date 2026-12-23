# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The worker watches its launcher and stops as on a stop request (#610)."""

from types import SimpleNamespace

import pytest

from sethlans_worker_agent import agent, agent_shutdown


class _Stop(Exception):
    """Ends ``main`` at its first log line."""


def test_launcher_gone_requests_the_shutdown(mocker):
    """#610: the same path as the stop file."""
    request = mocker.patch.object(agent_shutdown, "request_shutdown")

    agent_shutdown.launcher_gone()

    request.assert_called_once_with()


def test_the_agent_watches_the_launcher_before_anything_that_can_block(mocker):
    """#610: before enrollment, with the worker's limit."""
    start = mocker.patch.object(agent.launcher_watch, "start")
    mocker.patch.object(agent.stop_watch, "start")
    mocker.patch.object(agent.signal, "signal")
    mocker.patch.object(agent, "_parse_args", return_value=SimpleNamespace(loglevel="INFO"))
    mocker.patch.object(agent, "configure_logging")
    mocker.patch.object(agent.logger, "info", side_effect=_Stop)

    with pytest.raises(_Stop):
        agent.main([])

    start.assert_called_once_with(agent_shutdown.launcher_gone, 30.0)
