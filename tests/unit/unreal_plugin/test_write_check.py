# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-3 (write check) and the hard rules: a run may change only UnrealBuildTool's engine cache, the folder time of
``UbtRuns`` and Zen's record for its own work folder; anything else, and a changed registry key, is listed."""
import os
import subprocess
import sys
import types

import pytest

from tools.unreal_plugin_builder import watch
from tools.unreal_plugin_builder.errors import BuildFailed


def _touch(path, content=b"x", when=1_000_000_000):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (when, when))


def _world(tmp_path):
    """A fake engine, a fake ProgramData and a projects folder, and the environment pointing at them."""
    engine = tmp_path / "engine"
    _touch(engine / "Engine" / "Saved" / "Logs" / "old.log")
    (engine / "Engine" / "Intermediate" / "UbtRuns").mkdir(parents=True)
    _touch(tmp_path / "ProgramData" / "Epic" / "Zen" / "States" / "other-id", b"another folder")
    _touch(tmp_path / "Documents" / "Unreal Projects" / "Artist" / "Artist.uproject")
    environ = {"LOCALAPPDATA": str(tmp_path / "Local"), "APPDATA": str(tmp_path / "Roaming"),
               "PROGRAMDATA": str(tmp_path / "ProgramData")}
    work = tmp_path / "work"
    work.mkdir()
    return engine, work, watch.default_roots("Win64", engine, environ=environ, home=tmp_path)


def _changes(engine, work, roots, act):
    before = watch.snapshot(roots)
    act()
    return watch.changes(before, watch.snapshot(roots), engine, work)


def test_the_engine_cache_the_ubt_runs_folder_time_and_our_zen_record_are_allowed(tmp_path):
    engine, work, roots = _world(tmp_path)
    states = tmp_path / "ProgramData" / "Epic" / "Zen" / "States"

    def act():
        _touch(engine / "Engine" / "Saved" / "UnrealBuildTool" / "Cache" / "ab" / "x.bin", when=2_000_000_000)
        os.utime(engine / "Engine" / "Intermediate" / "UbtRuns", (2_000_000_000, 2_000_000_000))
        _touch(states / "own-id", ("data " + str(work)).encode(), when=2_000_000_000)
    assert _changes(engine, work, roots, act) == []


def test_any_other_write_is_listed(tmp_path):
    engine, work, roots = _world(tmp_path)
    states = tmp_path / "ProgramData" / "Epic" / "Zen" / "States"

    def act():
        _touch(engine / "Engine" / "Saved" / "Logs" / "old.log", b"changed", when=2_000_000_000)
        _touch(engine / "Engine" / "Saved" / "Config" / "new.ini", when=2_000_000_000)
        _touch(tmp_path / "Documents" / "Unreal Projects" / "Artist" / "Saved.txt", when=2_000_000_000)
        _touch(states / "foreign-id", b"not our folder", when=2_000_000_000)
        os.remove(states / "other-id")
    found = "\n".join(_changes(engine, work, roots, act))
    for path in ("old.log", "new.ini", "Saved.txt", "foreign-id", "other-id"):
        assert path in found


def _registry_changes(tmp_path, exports):
    engine, work, _roots = _world(tmp_path)
    texts = iter(exports)

    def run(argv, **kwargs):
        with open(argv[3], "wb") as handle:
            handle.write(next(texts))
        return subprocess.CompletedProcess(argv, 0)
    environ = {"LOCALAPPDATA": str(tmp_path / "Local"), "APPDATA": str(tmp_path / "Roaming"),
               "PROGRAMDATA": str(tmp_path / "ProgramData")}
    guard = watch.Watch("Win64", engine, work, environ=environ, home=tmp_path, run=run)
    guard.start()
    return guard.finish()


def test_a_changed_registry_key_is_listed(tmp_path):
    assert _registry_changes(tmp_path, [b"v1", b"v2"]) == [f"changed: registry key {watch.REGISTRY_KEY}"]


def test_an_unchanged_registry_key_is_not_listed(tmp_path):
    assert _registry_changes(tmp_path, [b"v1", b"v1"]) == []


def test_a_zen_record_naming_a_longer_folder_name_is_not_ours(tmp_path):
    """UP-BLD-4: the allowance for Zen's record uses the path-boundary match."""
    engine, work, roots = _world(tmp_path)
    states = tmp_path / "ProgramData" / "Epic" / "Zen" / "States"

    def act():
        _touch(states / "near-id", f"{work}2".encode(), when=2_000_000_000)
    assert "near-id" in "\n".join(_changes(engine, work, roots, act))


def test_a_failed_registry_export_is_an_error_unless_the_key_does_not_exist(tmp_path):
    """UP-BLD-3: a failed export of a key that exists is never read as unchanged."""
    def failing(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 1, stdout=b"", stderr=b"access denied")
    assert watch.export_registry(tmp_path / "x.reg", failing, key_exists=lambda: False) is None
    with pytest.raises(BuildFailed, match="access denied"):
        watch.export_registry(tmp_path / "x.reg", failing, key_exists=lambda: True)


def test_a_registry_key_check_that_cannot_answer_is_an_error_not_missing(monkeypatch):
    """UP-BLD-4: only FileNotFoundError means the key is missing; a PermissionError is a BuildFailed."""
    def denied(*args):
        raise PermissionError("denied")
    fake = types.SimpleNamespace(HKEY_CURRENT_USER=0, OpenKey=denied)
    monkeypatch.setitem(sys.modules, "winreg", fake)
    with pytest.raises(BuildFailed, match="could not be checked: denied"):
        watch._key_exists()
    fake.OpenKey = lambda *a: (_ for _ in ()).throw(FileNotFoundError())
    assert watch._key_exists() is False
