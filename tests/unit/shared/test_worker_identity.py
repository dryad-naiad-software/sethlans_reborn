# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The shared accessor of the worker's identity keys (``shared.worker_identity``, ``shared.config_lock``).

WM-ID-1 (one accessor, create-if-missing under the shared lock, strict reads) and WM-NM-5 (the name request
read). The manager's ``write_worker_config`` and the worker use the same functions; nothing here imports
either package.
"""
import json
import uuid

import pytest

from shared import config_lock, worker_identity
from shared.worker_identity import WorkerIdentityError


@pytest.fixture
def path(tmp_path):
    return tmp_path / "worker" / "config.json"


def _read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def test_the_machine_id_is_made_once_and_kept(path):
    """WM-ID-1: a missing id is made (canonical lowercase uuid4), stored top level and never changes."""
    first = worker_identity.get_or_create_machine_id(path)
    assert uuid.UUID(first).version == 4 and first == str(uuid.UUID(first))
    assert worker_identity.get_or_create_machine_id(path) == first
    assert _read(path) == {"machine_id": first}


def test_other_keys_survive_the_creation(path):
    """WM-ID-1: creating the id keeps every other key of config.json."""
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"manager": {"host": "m"}, "worker_name": "Studio"}), encoding="utf-8")
    machine_id = worker_identity.get_or_create_machine_id(path)
    assert _read(path) == {"manager": {"host": "m"}, "worker_name": "Studio", "machine_id": machine_id}


@pytest.mark.parametrize("text, unreadable", [
    ("{not json", True), ("[1, 2]", True), ('{"machine_id": "NOT-A-UUID"}', False), ('{"machine_id": 5}', False),
], ids=["garbage", "not-an-object", "bad-shape", "not-text"])
def test_a_file_that_cannot_be_used_is_never_written(path, text, unreadable):
    """WM-ID-1, WM-PA-5: strict read; a file that exists but cannot be read, or holds a bad id, stays byte for byte."""
    path.parent.mkdir(parents=True)
    path.write_text(text, encoding="utf-8")
    with pytest.raises(WorkerIdentityError):
        worker_identity.get_or_create_machine_id(path)
    if unreadable:
        with pytest.raises(WorkerIdentityError):
            worker_identity.read_name_request(path)
    assert path.read_text(encoding="utf-8") == text


@pytest.mark.parametrize("stored, expected", [
    ({"seq": 3, "name": "Render 01"}, {"seq": 3, "name": "Render 01"}),
    ({"seq": True, "name": "Render 01"}, None),
    ({"seq": 0, "name": "Render 01"}, None),
    ({"seq": "3", "name": "Render 01"}, None),
    ({"seq": 3, "name": " Render  01"}, None),
    ({"seq": 3}, None),
    ("Render 01", None),
], ids=["good", "bool-seq", "zero-seq", "string-seq", "uncleaned-name", "no-name", "not-an-object"])
def test_read_name_request_returns_only_a_well_formed_request(path, stored, expected):
    """WM-NM-5, WM-NM-6: the request is {seq: strict int 1..2^63-1, name: cleaned}; anything else is no request."""
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({"name_request": stored}), encoding="utf-8")
    assert worker_identity.read_name_request(path) == expected


def test_the_lock_is_shared_and_a_second_holder_times_out(path):
    """WM-ID-1: manager and worker take one lock file (config.json.lock beside config.json)."""
    assert config_lock.lock_path_for(path) == path.parent / "config.json.lock"
    with config_lock.CrossProcessLock(config_lock.lock_path_for(path)):
        with pytest.raises(config_lock.ConfigLockTimeoutError):
            with config_lock.CrossProcessLock(config_lock.lock_path_for(path), timeout=0):
                pass
    assert worker_identity.get_or_create_machine_id(path)  # released after the failed attempts


@pytest.mark.parametrize("value, ok", [
    ("8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b", True),
    ("8F14E45F-CEEA-4672-9A2B-7C3D1E0F5A6B", False),
    ("8f14e45fceea46729a2b7c3d1e0f5a6b", False),
    ("8f14e45f-ceea-4672-9a2b-7c3d1e0f5a6b\n", False),
    (None, False),
], ids=["canonical", "upper", "no-hyphens", "trailing-newline", "none"])
def test_canonical_uuid_shape(value, ok):
    """WM-NM-1: only the canonical lowercase hyphenated form (full match) is a worker uuid."""
    assert worker_identity.is_canonical_uuid(value) is ok
