# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's write of the local worker's ``config.json`` and the worker's own config store fit together
(WM-ID-1, WM-NM-5): one lock file, one machine id, and each keeps the other's keys.
"""
import json

from sethlans_worker_agent import config_store
from sethlans_worker_agent.config_store import paths
from sethlans_worker_agent.identity import name_request, snapshot
from shared import config_lock
from workers.services.filesystem_trust import write_worker_config

UUID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"


def _stored():
    return json.loads(config_store.user_config_path().read_text(encoding="utf-8"))


def test_the_manager_write_and_the_worker_store_keep_each_others_keys():
    """WM-ID-1, WM-NM-5: the worker's machine id and request survive the manager's write; the manager's
    enrollment and uuid are read back by the worker; the machine id is the same on both sides."""
    path = config_store.user_config_path()
    machine_id = snapshot.machine_id()
    name_request.create_request("Studio")

    write_worker_config(path, "token-1", "ab" * 32, "https://127.0.0.1:8080", "manager-1",
                        worker_uuid=UUID, worker_name="Studio")
    config_store.set("worker.paused", True)

    stored = _stored()
    assert stored["machine_id"] == machine_id == snapshot.snapshot().machine_id
    assert stored["name_request"] == {"seq": 1, "name": "Studio"} and stored["name_request_last_seq"] == 1
    assert (stored["worker_uuid"], stored["worker_name"], stored["manager"]["api_token"]) == (UUID, "Studio", "token-1")
    assert stored["worker"] == {"paused": True}
    assert paths.lockfile_path() == config_lock.lock_path_for(path)  # one lock file for both sides
