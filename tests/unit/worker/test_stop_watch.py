# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`sethlans_worker_agent.stop_watch` (issue #250)."""

from types import SimpleNamespace

import pytest

from sethlans_worker_agent import agent, stop_watch

ENV = "SETHLANS_WORKER_STOP_FILE"


class _Stop(Exception):
    """Ends ``main`` right after the watch is started."""


class _Event:
    """Stands in for the shutdown event: ``wait`` returns each given answer in turn, running ``on_wait``."""

    def __init__(self, *answers, on_wait=lambda: None):
        self.answers = list(answers)
        self.on_wait = on_wait

    def wait(self, timeout):
        self.on_wait()
        return self.answers.pop(0)


def _run(event):
    asked = []
    thread = stop_watch.start(lambda: asked.append(True), event)
    thread.join(timeout=5)
    assert not thread.is_alive()
    return asked


def test_the_stop_file_requests_the_shutdown_and_the_variable_is_removed(tmp_path, monkeypatch):
    """#250: the file, once it appears, takes the shutdown path; no child inherits the variable."""
    path = tmp_path / "worker.stop"
    monkeypatch.setenv(ENV, str(path))
    waits = []

    def _appear_on_second_wait():
        waits.append(1)
        if len(waits) == 2:
            path.touch()

    assert _run(_Event(False, False, on_wait=_appear_on_second_wait)) == [True]
    assert ENV not in stop_watch.os.environ


def test_a_shutdown_from_elsewhere_ends_the_watch(tmp_path, monkeypatch):
    """#250: the watcher asks for nothing once the worker is already shutting down."""
    monkeypatch.setenv(ENV, str(tmp_path / "worker.stop"))

    assert _run(_Event(True)) == []


def test_nothing_is_watched_without_the_variable(monkeypatch):
    """#250: a worker started by hand watches no file."""
    monkeypatch.delenv(ENV, raising=False)

    assert stop_watch.start(lambda: None, _Event()) is None


def test_the_agent_watches_before_anything_that_can_block(mocker):
    """#250: main starts the watch, on the shared shutdown path, before its first log line and setup."""
    start = mocker.patch.object(agent.stop_watch, "start")
    mocker.patch.object(agent.signal, "signal")
    mocker.patch.object(agent, "_parse_args", return_value=SimpleNamespace(loglevel="INFO"))
    mocker.patch.object(agent, "configure_logging")
    mocker.patch.object(agent.logger, "info", side_effect=_Stop)

    with pytest.raises(_Stop):
        agent.main([])

    start.assert_called_once_with(agent.agent_shutdown.request_shutdown, agent._shutdown_event)
