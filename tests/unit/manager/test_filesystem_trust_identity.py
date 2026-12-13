# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Unit tests for the identity keys ``filesystem_trust`` keeps and writes in the worker's ``config.json``
(worker management WM-ID-1, WM-NM-1, WM-NM-5): merge, strict read, owner-only folder.
"""

import json
from unittest.mock import patch

import pytest

from shared.worker_identity import WorkerIdentityError
from workers.services.filesystem_trust import get_worker_config_path, write_worker_config

SAMPLE_TOKEN = "abc123token"
SAMPLE_FINGERPRINT = "aa" * 32
SAMPLE_URL = "https://127.0.0.1:8080"
SAMPLE_MANAGER_ID = "mgr-uuid-001"
SAMPLE_UUID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"


@pytest.fixture
def config_path(tmp_path):
    return tmp_path / "worker" / "config.json"


@pytest.mark.parametrize("text", ["NOT VALID JSON", "[1, 2, 3]"], ids=["corrupt", "not-an-object"])
def test_a_file_that_cannot_be_read_is_never_overwritten(config_path, text):
    """WM-ID-1: strict read under the lock; an existing config.json that cannot be read or parsed is
    left byte for byte (it may hold the worker's machine id and token)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(text, encoding="utf-8")

    with pytest.raises(WorkerIdentityError):
        write_worker_config(
            config_path, SAMPLE_TOKEN, SAMPLE_FINGERPRINT,
            SAMPLE_URL, SAMPLE_MANAGER_ID,
        )
    assert config_path.read_text(encoding="utf-8") == text


def test_the_identity_keys_are_kept_and_the_machine_id_is_made_once(config_path):
    """WM-ID-1, WM-NM-5: machine_id, worker_uuid, worker_name, name_request and name_request_last_seq are
    top-level keys the merge keeps; a missing machine_id is created and then stays."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    kept = {
        "machine_id": "8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b", "worker_uuid": SAMPLE_UUID, "worker_name": "Studio",
        "name_request": {"seq": 2, "name": "Studio 2"}, "name_request_last_seq": 2,
    }
    config_path.write_text(json.dumps(dict(kept, manager={"api_token": "old"})), encoding="utf-8")

    write_worker_config(config_path, SAMPLE_TOKEN, SAMPLE_FINGERPRINT, SAMPLE_URL, SAMPLE_MANAGER_ID)
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert {key: data[key] for key in kept} == kept and data["manager"]["api_token"] == SAMPLE_TOKEN

    config_path.write_text(json.dumps({}), encoding="utf-8")
    write_worker_config(config_path, SAMPLE_TOKEN, SAMPLE_FINGERPRINT, SAMPLE_URL, SAMPLE_MANAGER_ID)
    first = json.loads(config_path.read_text(encoding="utf-8"))["machine_id"]
    write_worker_config(config_path, "next", SAMPLE_FINGERPRINT, SAMPLE_URL, SAMPLE_MANAGER_ID)
    assert json.loads(config_path.read_text(encoding="utf-8"))["machine_id"] == first


def test_the_answers_uuid_and_name_are_written_at_the_top_level(config_path):
    """WM-NM-1: the local worker's uuid and name come from auto-enroll's envelope, outside ``manager``."""
    write_worker_config(config_path, SAMPLE_TOKEN, SAMPLE_FINGERPRINT, SAMPLE_URL, SAMPLE_MANAGER_ID,
                        worker_uuid=SAMPLE_UUID, worker_name="Studio")
    data = json.loads(config_path.read_text(encoding="utf-8"))
    assert (data["worker_uuid"], data["worker_name"]) == (SAMPLE_UUID, "Studio")
    assert "worker_uuid" not in data["manager"]


def test_a_new_identity_folder_is_made_owner_only(tmp_path, monkeypatch):
    """WM-ID-1 (security): the manager-and-worker first start creates the folder through the shared owner-only
    helper, not a plain mkdir."""
    folder = tmp_path / "worker"
    monkeypatch.setenv("SETHLANS_WORKER_DATA_DIR", str(folder))
    with patch("workers.services.filesystem_trust.ensure_restricted_dir") as restrict:
        get_worker_config_path()
    restrict.assert_called_once_with(folder)
