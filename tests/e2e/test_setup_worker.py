# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A worker set up from a clean machine through the launcher against another manager.

The other manager is the e2e suite's own (``process_manager``: Waitress and Caddy, its own
scratch folders, a known enrollment key, the session Blender cache as in
``enrollment_helpers``, so the worker's Blender sync downloads nothing online), started before
the loop. The loop runs from source (``setup_harness``); the test makes the setup page's calls
through the launcher's Caddy. Runs on every OS; about 20-40 s.
"""
import time
from pathlib import Path

import pytest
from cryptography import x509

from shared import settings_file
from shared.cert_utils import get_cert_fingerprint
from tests.e2e import blender_cache
from tests.e2e.helpers import admin_login
from tests.e2e.manager_diagnosis import describe
from tests.e2e.process_manager import (
    ADMIN_PASSWORD as OTHER_ADMIN_PASSWORD, ADMIN_USERNAME as OTHER_ADMIN, build_manager_env, find_free_port,
    generate_secrets, kill_process_tree, manager_cert_path, manager_session, setup_database, start_manager,
    wait_for_manager,
)
from tests.e2e.setup_harness import TIMEOUT_S, data_root, setup_run, worker_section  # noqa: F401 - fixtures
from tests.integration.manager.setup_mode.caddy_front import caddy_binary_or_skip
from workers.enrollment_key import generate_key

pytestmark = pytest.mark.timeout(TIMEOUT_S, method="thread")

HEARTBEAT_S = 90
POLL_S = 1.0


@pytest.fixture
def other_manager(tmp_path_factory):
    """The manager the worker enrolls with; stopped at teardown, its Blender builds then saved."""
    caddy_binary_or_skip()
    folder = tmp_path_factory.mktemp("other-manager")
    port = find_free_port()
    secrets = generate_secrets()
    env = build_manager_env(folder / "db.sqlite3", folder / "media", secrets["enrollment_key"],
                            secrets["secret_key"], port)
    blender_cache.prepare(env)
    proc = None
    try:
        setup_database(env)
        proc = start_manager(env, port)
        base_url = f"https://127.0.0.1:{port}"
        wait_for_manager(base_url, proc=proc)
        blender_cache.seed(env)
        session = manager_session(env)
        admin_login(session, base_url, OTHER_ADMIN, OTHER_ADMIN_PASSWORD)
        yield {"url": base_url, "key": secrets["enrollment_key"], "cert": manager_cert_path(env),
               "session": session, "proc": proc}
    finally:
        try:
            if proc is not None:
                kill_process_tree(proc)
        finally:
            blender_cache.save(env)


def _answers(run, manager, key) -> dict:
    return {"mode": "worker", "data_folder": {"path": str(run.data_root)}, "worker": worker_section(),
            "manager": {"url": manager["url"], "enrollment_key": key, "name": "Farm"}}


def _fingerprint(cert_path: Path) -> str:
    return get_cert_fingerprint(x509.load_pem_x509_certificate(cert_path.read_bytes()))


def _workers(manager) -> list:
    resp = manager["session"].get(f"{manager['url']}/api/heartbeat/", timeout=30)
    assert resp.status_code == 200, resp.text
    return resp.json()


def _wait_for_heartbeat(manager) -> dict:
    """The worker row once a heartbeat has filled ``os``: enrollment sets ``last_seen``
    itself (``views/enroll.py``), only the heartbeat's full registration writes ``os``."""
    deadline = time.monotonic() + HEARTBEAT_S
    while True:
        beating = [worker for worker in _workers(manager) if worker.get("os")]
        if beating:
            return beating[0]
        if time.monotonic() >= deadline:
            raise AssertionError(f"no heartbeat within {HEARTBEAT_S} s: {_workers(manager)}")
        time.sleep(POLL_S)


def _wrong_key(right: str) -> str:
    key = generate_key()
    while key == right:
        key = generate_key()
    return key


def test_wrong_key_stays_in_setup_then_the_right_key_enrolls_and_heartbeats(other_manager, setup_run):  # noqa: F811
    """AC-2, FR-WK-8 (worker only): a wrong enrollment key is refused on the key
    field with ``invalid_key``; ``sethlans.ini`` has no ``completed_at`` and the machine stays in
    setup with no worker on the manager. The right key then enrolls: the finish answer and
    ``config.json`` hold the manager certificate's fingerprint, the launcher runs the worker only
    (no manager port) and the worker's heartbeat reaches the manager."""
    manager = other_manager
    setup_run.extra_logs.append(lambda: describe(manager["proc"]))  # #669
    run = setup_run.start()
    run.wait_state("SETUP", 60)
    client = run.setup_client()

    refused = client.submit(_answers(run, manager, _wrong_key(manager["key"])))

    assert refused.status == 400, refused.raw
    assert refused.json()["error"] == "invalid_key"
    assert list(refused.json()["fields"]) == ["manager.enrollment_key"]
    assert settings_file.setup_finished() is None
    assert not settings_file.read_settings().has_option("setup", "completed_at")
    assert run.state()["state"] == "SETUP"
    assert _workers(manager) == []

    accepted = client.submit(_answers(run, manager, manager["key"]))

    assert accepted.status == 200, accepted.raw
    fingerprint = _fingerprint(manager["cert"])
    finish = accepted.json()["worker"]
    assert finish["enrolled"] is True and finish["cert_fingerprint"] == fingerprint, finish
    assert run.wait_state("RUNNING")["port"] is None
    assert run.worker_config()["manager"]["cert_fingerprint"] == fingerprint
    with run.explained():
        worker = _wait_for_heartbeat(manager)
    assert worker["approval"] == "pending", worker  # WM-ENR-2: a key-enrolled worker waits for an admin
    assert [row["id"] for row in _workers(manager)] == [worker["id"]]
