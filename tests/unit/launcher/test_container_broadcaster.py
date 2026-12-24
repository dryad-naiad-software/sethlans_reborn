# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.container_broadcaster` (issue #416).

The Docker manager never announced itself: nothing in the container
started the broadcaster. These tests guard that the container starts it
from the manager's published params, only once they exist, stops it on
shutdown, and that a failure to start it is logged without raising (so
the manager keeps running). ``MulticastBroadcaster`` is a fake; nothing
is sent.
"""

from __future__ import annotations

import json

import pytest

from launcher import broadcaster_supervisor
from launcher.broadcaster_supervisor import BROADCASTER_PARAMS_FILENAME
from launcher.container_broadcaster import BROADCASTER_STOP_TIMEOUT, ContainerBroadcaster

PARAMS = {
    "manager_id": "6f1c0d2e-0000-4000-8000-000000000416",
    "manager_boot_id": "boot",
    "name": "Render Farm",
    "host": "farm-host",
    "ip": "192.0.2.10",
    "port": 9443,
    "version": "1.2.3",
}


class _FakeMulticastBroadcaster:
    """Stands in for ``workers.multicast_broadcaster.MulticastBroadcaster`` (a Thread)."""

    instances: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        _FakeMulticastBroadcaster.instances.append(self)

    def start(self):
        self.calls.append("start")

    def stop(self):
        self.calls.append("stop")

    def join(self, timeout=None):
        self.calls.append(("join", timeout))

    def is_alive(self):
        return False


@pytest.fixture
def fake_cls(monkeypatch):
    _FakeMulticastBroadcaster.instances = []
    monkeypatch.setattr(
        broadcaster_supervisor, "_load_multicast_broadcaster_cls", lambda: _FakeMulticastBroadcaster,
    )
    return _FakeMulticastBroadcaster


def _publish(folder, params=PARAMS):
    (folder / BROADCASTER_PARAMS_FILENAME).write_text(json.dumps(params), encoding="utf-8")


def test_starts_only_once_params_are_published_with_their_values(fake_cls, tmp_path):
    """#416: the announcement carries the manager's ID, name, address, port and version."""
    broadcaster = ContainerBroadcaster(tmp_path)
    broadcaster.poll()
    assert fake_cls.instances == []

    _publish(tmp_path)
    broadcaster.poll()
    broadcaster.poll()

    assert len(fake_cls.instances) == 1
    started = fake_cls.instances[0]
    assert started.kwargs == {
        "manager_id": PARAMS["manager_id"], "name": "Render Farm", "host": "farm-host",
        "ip": "192.0.2.10", "port": 9443, "version": "1.2.3",
    }
    assert started.calls == ["start"]


def test_stop_stops_and_joins_within_the_budget(fake_cls, tmp_path, mocker):
    """#416: docker stop ends the announcements without waiting long."""
    ended = mocker.spy(broadcaster_supervisor.polled_wait, "thread_ended")
    _publish(tmp_path)
    broadcaster = ContainerBroadcaster(tmp_path)
    broadcaster.stop()  # nothing started yet: no-op
    broadcaster.poll()

    broadcaster.stop()
    broadcaster.stop()

    calls = fake_cls.instances[0].calls
    assert [call if isinstance(call, str) else call[0] for call in calls] == ["start", "stop", "join"]
    assert [call.args[1] for call in ended.call_args_list] == [BROADCASTER_STOP_TIMEOUT]
    assert BROADCASTER_STOP_TIMEOUT <= 1.0


def test_start_failure_is_logged_once_and_never_raises(fake_cls, tmp_path, caplog, monkeypatch):
    """#416: a broadcaster that cannot start must not stop the manager."""
    def _boom(self):
        raise OSError("no multicast")

    monkeypatch.setattr(fake_cls, "start", _boom)
    _publish(tmp_path)
    broadcaster = ContainerBroadcaster(tmp_path)

    broadcaster.poll()
    broadcaster.poll()

    errors = [r for r in caplog.records if r.name == "sethlans.container" and r.levelname == "ERROR"]
    assert len(errors) == 1
    assert "manager keeps running" in errors[0].getMessage()
    assert len(fake_cls.instances) == 1
    broadcaster.stop()  # nothing to stop


def test_clear_stale_params_removes_an_earlier_containers_file(fake_cls, tmp_path):
    """#416: a file left in /data by a killed container must not start the broadcaster."""
    broadcaster = ContainerBroadcaster(tmp_path)
    broadcaster.clear_stale_params()  # none there: fine
    _publish(tmp_path)

    broadcaster.clear_stale_params()
    broadcaster.poll()

    assert not (tmp_path / BROADCASTER_PARAMS_FILENAME).exists()
    assert fake_cls.instances == []
