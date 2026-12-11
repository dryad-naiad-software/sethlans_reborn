# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
connection.json (BA-NET-6) and a revoked token (BA-NET-8).

``client_home`` and ``user_folder`` (conftest) give a scratch profile.
"""
import json
import os
import time
import types

import pytest

from blender_addon.sethlans.core import connection, store, tls_client
from blender_addon.sethlans.core.errors import StoreRefused
from blender_addon.sethlans.core.task import Task

from ._fakes import FINGERPRINT, TOKEN, URL, FakeManager, private_folder, stored_connection

POSIX_MODES = pytest.mark.skipif(not hasattr(os, 'getuid'), reason="no POSIX file modes or owners")
KEYS = {"version", "manager_url", "fingerprint", "token", "token_id", "username", "computer_name"}
OUTSIDE_TEXT = ("The folder {folder} is outside your user profile; "
                "other users of this computer could read the Sethlans token there.")


def _write_valid(folder):
    data = {"version": 1, "manager_url": URL, "fingerprint": FINGERPRINT, "token": TOKEN, "token_id": 7,
            "username": "artist", "computer_name": "studio-pc"}
    path = folder / store.STORE_NAME
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


class TestStore:
    def test_save_writes_the_content_and_load_reads_it(self, user_folder):
        """BA-NET-6: the file holds exactly the listed keys with version 1; no temporary file is left."""
        store.save(user_folder, stored_connection())
        data = json.loads((user_folder / store.STORE_NAME).read_text(encoding="utf-8"))
        assert set(data) == KEYS and data["version"] == 1 and data["token"] == TOKEN
        assert os.listdir(user_folder) == [store.STORE_NAME]
        assert store.load(user_folder) == stored_connection()

    def test_write_is_atomic(self, user_folder, monkeypatch):
        """BA-NET-6: written to a temporary file and moved with os.replace; a failed move keeps the old file."""
        old = _write_valid(user_folder).read_bytes()

        def failing_replace(src, dst):
            raise OSError("disk full")

        monkeypatch.setattr(store.os, 'replace', failing_replace)
        with pytest.raises(OSError):
            store.save(user_folder, store.Connection(URL, "cd" * 32, TOKEN, 8, "other", "pc"))
        assert (user_folder / store.STORE_NAME).read_bytes() == old
        assert os.listdir(user_folder) == [store.STORE_NAME]

    def test_a_move_refused_while_the_file_is_open_is_tried_again_for_two_seconds(self, user_folder, monkeypatch):
        """BA-NET-6 (L7): ``PermissionError`` (Windows, the file open in another process) is retried, then written."""
        real, calls, now = os.replace, [], [0.0]

        def busy_twice(src, dst):
            calls.append(src)
            if len(calls) < 3:
                raise PermissionError(13, "in use")
            real(src, dst)

        monkeypatch.setattr(store.os, 'replace', busy_twice)
        monkeypatch.setattr(store._pause, 'wait', lambda seconds: now.__setitem__(0, now[0] + seconds))
        monkeypatch.setattr(store, 'time', types.SimpleNamespace(monotonic=lambda: now[0], time=store.time.time))
        store.save(user_folder, stored_connection())
        assert len(calls) == 3 and store.load(user_folder) == stored_connection()

    def test_a_move_that_stays_refused_fails_after_two_seconds_and_leaves_no_temporary_file(self, user_folder, monkeypatch):
        """BA-NET-6 (L7): the retry ends at 2 s on the fake clock; the error is raised and the folder is clean."""
        now = [0.0]

        def busy(src, dst):
            raise PermissionError(13, "in use")

        monkeypatch.setattr(store.os, 'replace', busy)
        monkeypatch.setattr(store._pause, 'wait', lambda seconds: now.__setitem__(0, now[0] + seconds))
        monkeypatch.setattr(store, 'time', types.SimpleNamespace(monotonic=lambda: now[0], time=store.time.time))
        with pytest.raises(PermissionError):
            store.save(user_folder, stored_connection())
        assert 2.0 <= now[0] < 2.2 and os.listdir(user_folder) == []

    @POSIX_MODES
    def test_file_mode_is_0600(self, user_folder):
        """BA-NET-6: on POSIX the file is created with mode 0o600."""
        store.save(user_folder, stored_connection())
        assert os.stat(user_folder / store.STORE_NAME).st_mode & 0o777 == 0o600

    @pytest.mark.parametrize('name', ["elsewhere", "home2"])
    def test_folder_outside_home_is_refused_and_its_file_kept(self, client_home, tmp_path, name):
        """BA-NET-6: a folder outside the home (a sibling '<home>2' too) is refused; its valid connection.json
        is neither used nor deleted, and no token is written there."""
        outside = private_folder(tmp_path / name / "sethlans")
        path = _write_valid(outside)
        before = path.read_bytes()
        with pytest.raises(StoreRefused) as caught:
            store.load(outside)
        assert caught.value.text == OUTSIDE_TEXT.format(folder=outside)
        with pytest.raises(StoreRefused):
            store.save(outside, stored_connection())
        assert path.read_bytes() == before

    @pytest.mark.skipif(os.name != 'nt', reason="the profile data folders are a Windows rule")
    @pytest.mark.parametrize('variable', ['APPDATA', 'LOCALAPPDATA'])
    def test_windows_profile_data_folder_is_accepted(self, client_home, tmp_path, monkeypatch, variable):
        """BA-NET-6: on Windows a folder in %APPDATA% or %LOCALAPPDATA% counts as inside the profile."""
        data_root = private_folder(tmp_path / "profile-data")
        monkeypatch.setenv(variable, str(data_root))
        folder = private_folder(data_root / "Blender" / "sethlans")
        store.save(folder, stored_connection())
        assert store.load(folder) == stored_connection()

    @POSIX_MODES
    @pytest.mark.parametrize('mode', [0o770, 0o707], ids=['group-writable', 'other-writable'])
    def test_shared_writable_folder_is_refused(self, user_folder, mode):
        """BA-NET-6: on POSIX a group- or other-writable folder is refused."""
        os.chmod(user_folder, mode)
        with pytest.raises(StoreRefused):
            store.save(user_folder, stored_connection())
        assert not (user_folder / store.STORE_NAME).exists()

    @pytest.mark.parametrize('content', [
        b"{not json", json.dumps({"version": 1}).encode(), json.dumps(["a"]).encode(),
        json.dumps({"version": True, "manager_url": URL, "fingerprint": FINGERPRINT, "token": TOKEN, "token_id": 7,
                    "username": "artist", "computer_name": "studio-pc"}).encode(),
    ], ids=['not-json', 'missing-keys', 'not-an-object', 'version-true'])
    def test_malformed_file_is_not_connected_and_removed(self, user_folder, content):
        """BA-NET-6: a malformed file (version 1 only, never ``true``) means "not connected" and is deleted."""
        path = user_folder / store.STORE_NAME
        path.write_bytes(content)
        assert store.load(user_folder) is None
        assert not path.exists()

    def test_too_deeply_nested_file_is_not_connected(self, user_folder, monkeypatch):
        """BA-NET-6: JSON nested past the parser's depth (RecursionError, injected) is a malformed file."""
        def too_deep(*args, **kwargs):
            raise RecursionError("maximum recursion depth exceeded while decoding a JSON array")

        path = user_folder / store.STORE_NAME
        path.write_bytes(b"[[[]]]")
        monkeypatch.setattr(store, 'json', types.SimpleNamespace(loads=too_deep, dumps=json.dumps))
        assert store.load(user_folder) is None
        assert not path.exists()

    def test_stale_temporary_files_are_removed(self, user_folder):
        """BA-NET-6: an interrupted write's old .connection.json.<16 hex>.tmp goes; fresh ones and others stay."""
        now = time.time()
        names = {".connection.json.0123456789abcdef.tmp": now - 120, ".connection.json.fedcba9876543210.tmp": now,
                 ".connection.json.xyz.tmp": now - 120, "notes.tmp": now - 120}
        for name, stamp in names.items():
            (user_folder / name).write_bytes(b"{}")
            os.utime(user_folder / name, (stamp, stamp))
        assert store.remove_stale_tmp(user_folder, now=now) == 1
        assert sorted(os.listdir(user_folder)) == sorted(set(names) - {".connection.json.0123456789abcdef.tmp"})

    def test_missing_file_is_not_connected(self, user_folder):
        """BA-NET-6: a missing file means "not connected"."""
        assert store.load(user_folder) is None


def test_revoked_token_removes_only_the_token(user_folder, monkeypatch):
    """BA-NET-8: a 401 on a token call deletes the store's token, keeps address and fingerprint, says so."""
    store.save(user_folder, stored_connection())
    manager = FakeManager({('GET', '/api/client-tokens/me/'): (401, {"detail": "Invalid or revoked token."})})
    monkeypatch.setattr(tls_client, 'open_pinned', manager.open_pinned)
    task = Task('check', connection.check, (stored_connection(), str(user_folder))).start()
    task.thread.join(5)
    manager.close()
    assert not task.is_alive()
    assert task.drain() == [('revoked', "This computer was disconnected by the manager. Connect again with a new code.")]
    kept = store.load(user_folder)
    assert (kept.manager_url, kept.fingerprint, kept.token, kept.username) == (URL, FINGERPRINT, None, "artist")
    assert manager.conn_for('/api/client-tokens/me/').headers['Authorization'] == f"Bearer {TOKEN}"
