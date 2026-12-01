# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Docker image's discovery settings reach the announcement (issue #416).

Real parts together: the manager's start-up (``initialize_runtime_state``
with the real database row and settings, as ``run_manager`` calls it)
publishes ``broadcaster_params.json`` under ``SETHLANS_MANAGER_DATA_DIR``,
and the container entrypoint's :class:`ContainerBroadcaster` finds it
there and starts the broadcaster. Only the TLS fingerprint and the
broadcaster thread (which would send real multicast) are faked.
"""

from __future__ import annotations

import pytest

from launcher import broadcaster_supervisor
from launcher.container_broadcaster import ContainerBroadcaster
from sethlans_manager import runtime_state
from sethlans_manager.bind_config import get_manager_bind
from sethlans_manager.runtime_init import (
    PUBLISH_BROADCASTER_PARAMS_ENV,
    get_enrollment_config,
    initialize_runtime_state,
)

_STATE_FIELDS = (
    "manager_id", "manager_boot_id", "cert_fingerprint", "broadcaster_name",
    "broadcaster_host", "broadcaster_ip", "broadcaster_port", "broadcaster_version",
)


@pytest.fixture
def container_env(monkeypatch, tmp_path):
    """The image's env: data in a per-test /data, the compose discovery settings set."""
    data = tmp_path / "data"
    data.mkdir()
    monkeypatch.setenv("SETHLANS_MANAGER_DATA_DIR", str(data))
    monkeypatch.setenv("SETHLANS_ENROLLMENT_NAME", "Studio Farm")
    monkeypatch.setenv("SETHLANS_ENROLLMENT_ADVERTISED_IP", "198.51.100.23")
    monkeypatch.setenv("SETHLANS_MANAGER_PORT", "9443")
    monkeypatch.delenv(PUBLISH_BROADCASTER_PARAMS_ENV, raising=False)
    monkeypatch.delenv("SETHLANS_SECURITY_ENROLLMENT_KEY", raising=False)
    for field in _STATE_FIELDS:  # restored after the test
        monkeypatch.setattr(runtime_state, field, getattr(runtime_state, field, None), raising=False)
    monkeypatch.setattr("shared.cert_utils.get_cert_fingerprint", lambda _cert: "AA:BB")
    return data


@pytest.mark.django_db
def test_compose_discovery_settings_reach_the_broadcaster(container_env, monkeypatch):
    """#416: name, advertised IP, port and manager ID from the container's start-up."""
    from workers.models import ManagerSettings

    started = []

    class _Fake:
        def __init__(self, **kwargs):
            started.append(kwargs)

        def start(self):
            pass

    monkeypatch.setattr(broadcaster_supervisor, "_load_multicast_broadcaster_cls", lambda: _Fake)
    host, port = get_manager_bind()

    initialize_runtime_state(object(), get_enrollment_config(), host, port)
    ContainerBroadcaster(broadcaster_supervisor.broadcaster_params_dir()).poll()

    assert len(started) == 1
    kwargs = started[0]
    assert kwargs["manager_id"] == str(ManagerSettings.objects.get(pk=1).manager_id)
    assert kwargs["name"] == "Studio Farm"
    assert kwargs["ip"] == "198.51.100.23"
    assert kwargs["port"] == 9443
