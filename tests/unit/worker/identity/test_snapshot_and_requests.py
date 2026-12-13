# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's identity read and the name request (WM-ID-1, WM-NM-3, WM-NM-5).

``config.json`` lives in a temporary folder (the worker conftest's ``isolated_worker_identity``).
"""
import json
import os
import stat

import pytest

from shared import restrict_folder

from sethlans_worker_agent import config_store
from sethlans_worker_agent.identity import name_request, snapshot

UUID = "3f2b8c1e-5d4a-4e6f-9a7b-1c2d3e4f5a6b"


def _write(data):
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _stored():
    return json.loads(config_store.user_config_path().read_text(encoding="utf-8"))


def test_snapshot_reads_everything_once_and_makes_the_machine_id():
    """WM-ID-1, WM-NM-5: one read gives machine id (made when missing), request, uuid, name and token."""
    _write({"manager": {"api_token": "tok"}, "worker_uuid": UUID, "worker_name": "Studio",
            "name_request": {"seq": 2, "name": "Studio 2"}})
    snap = snapshot.snapshot()
    assert (snap.request, snap.worker_uuid, snap.worker_name, snap.token) == (
        {"seq": 2, "name": "Studio 2"}, UUID, "Studio", "tok")
    assert snap.machine_id == _stored()["machine_id"] == snapshot.machine_id()


def test_snapshot_ignores_a_stored_uuid_of_the_wrong_shape():
    """WM-NM-1: a saved worker uuid that is not canonical is treated as none."""
    _write({"worker_uuid": UUID.upper()})
    assert snapshot.snapshot().worker_uuid is None and snapshot.stored_worker_uuid() is None


def test_snapshot_of_an_unreadable_file_raises_and_writes_nothing():
    """WM-ID-1: strict read; the file is never replaced by a new identity."""
    path = config_store.user_config_path()
    path.parent.mkdir(parents=True)
    path.write_text("{broken", encoding="utf-8")
    with pytest.raises(snapshot.WorkerIdentityError):
        snapshot.snapshot()
    assert path.read_text(encoding="utf-8") == "{broken"


def test_requests_take_growing_seqs_and_the_counter_never_goes_back():
    """WM-NM-5: seq is name_request_last_seq + 1, written with the request; a newer request replaces the older."""
    first = name_request.create_request("Studio")
    second = name_request.create_request("Studio 2")
    assert (first["seq"], second["seq"]) == (1, 2)
    assert _stored()["name_request"] == second and _stored()["name_request_last_seq"] == 2


def test_the_seq_is_past_a_pending_request_when_the_counter_is_missing():
    """WM-NM-5: a request already saved without a counter still gives a larger seq."""
    _write({"name_request": {"seq": 7, "name": "Old"}})
    assert name_request.create_request("New")["seq"] == 8


def test_a_moved_counter_is_read_again(mocker):
    """WM-NM-5: the write expects the counter unchanged; when another writer moved it, the seq is made again."""
    real = config_store.set_many
    moved = []

    def moved_once(pairs, expect=None):
        if expect and not moved:
            moved.append(True)
            real([("name_request_last_seq", 5)])  # the other writer, just before ours
        return real(pairs, expect=expect)

    mocker.patch.object(config_store, "set_many", side_effect=moved_once)
    assert name_request.create_request("Studio")["seq"] == 6
    assert _stored()["name_request_last_seq"] == 6


@pytest.mark.parametrize("raw, ok", [("  Render   01 ", "Render 01"), ("", None), ("x" * 64, None), ("Zoë", None),
                                     (None, None)])
def test_check_name_cleans_or_refuses_with_the_rules_message(raw, ok):
    """WM-NM-3: the worker page, setup and SETHLANS_WORKER_NAME all use this check."""
    if ok is None:
        with pytest.raises(name_request.NameRequestError, match="1 to 63 characters"):
            name_request.check_name(raw)
    else:
        assert name_request.check_name(raw) == ok


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_a_new_identity_folder_is_owner_only_whoever_creates_it(isolated_worker_identity):
    """WM-ID-1 (security): the first read in an empty folder creates it 0700."""
    snapshot.snapshot()
    assert stat.S_IMODE(isolated_worker_identity.stat().st_mode) == 0o700


def test_a_new_identity_folder_gets_the_windows_acl(isolated_worker_identity, mocker):
    """WM-ID-1 (security): on Windows the new folder gets icacls /inheritance:r /grant:r <user>:F."""
    mocker.patch.object(restrict_folder.platform, "system", return_value="Windows")
    mocker.patch.dict(os.environ, {"USERNAME": "worker-user"})
    run = mocker.patch.object(restrict_folder.subprocess, "run")
    snapshot.snapshot()
    assert run.call_args.args[0] == ["icacls", str(isolated_worker_identity), "/inheritance:r", "/grant:r",
                                     "worker-user:F"]
