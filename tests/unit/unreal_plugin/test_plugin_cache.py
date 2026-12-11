# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The cache of assembled Unreal plugin zips (UP-PKG-3; chunk 3 unit test 7)."""
import shutil
import threading
from pathlib import Path

from shared import blender_addon_build
from shared.unreal_plugin_build import cache


def _names(world):
    return sorted(p.name for p in cache.cache_dir().glob("*"))


def test_the_zip_is_built_into_the_data_folder_and_reused(world, mocker):
    """UP-PKG-3: size and SHA-256 kept; a restart reuses the file."""
    world.add()
    built = mocker.spy(cache, "build_plugin_zip")
    first = cache.get("5.8", "Win64", "1.2.3")
    assert first.path.name == f"SethlansUnreal-1.2.3-UE5.8-Win64-{first.sha256[:16]}.zip"
    assert first.size == first.path.stat().st_size
    assert cache.get("5.8", "Win64", "1.2.3") == first
    assert built.call_count == 1
    cache.reset()
    again = cache.get("5.8", "Win64", "1.2.3")
    assert (again.path, again.sha256) == (first.path, first.sha256)


def test_a_platform_that_is_not_ready_is_none(world):
    """UP-PKG-3: ``None`` and nothing written."""
    assert cache.get("5.8", "Win64", "1.2.3") is None
    assert not cache.cache_dir().exists()


def test_two_threads_asking_at_once_build_once(world, mocker):
    """UP-PKG-3: one lock per series and platform."""
    world.add()
    real = cache.build_plugin_zip
    gate = threading.Barrier(2)
    calls = []

    def slow(*args):
        calls.append(args)
        return real(*args)

    mocker.patch.object(cache, "build_plugin_zip", side_effect=slow)
    results = []

    def ask():
        gate.wait()
        results.append(cache.get("5.8", "Win64", "1.2.3"))

    threads = [threading.Thread(target=ask) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(calls) == 1
    assert results[0] == results[1] and results[0] is not None


def test_building_two_platforms_keeps_both_files(world):
    """UP-PKG-3: another platform's zip is never touched."""
    world.add(platform="Win64")
    world.add(platform="Linux")
    win = cache.get("5.8", "Win64", "1.2.3")
    linux = cache.get("5.8", "Linux", "1.2.3")
    assert win.path.is_file() and linux.path.is_file() and win.path != linux.path
    cache.get("5.8", "Win64", "1.2.4")
    assert linux.path.is_file()


def test_a_stale_file_of_the_same_platform_is_removed(world):
    """UP-PKG-3: older versions and leftover ``.part`` files of that key go; the current one stays."""
    world.add()
    folder = cache.cache_dir()
    folder.mkdir(parents=True)
    stale = folder / "SethlansUnreal-1.0.0-UE5.8-Win64-0123456789abcdef.zip"
    part = folder / "SethlansUnreal-1.0.0-UE5.8-Win64-0123456789abcdef.zip.part"
    other = folder / "SethlansUnreal-1.0.0-UE5.8-Linux-0123456789abcdef.zip"
    for path in (stale, part, other):
        path.write_bytes(b"old")
    current = cache.get("5.8", "Win64", "1.2.3")
    assert _names(world) == sorted([current.path.name, other.name])


def test_a_stale_file_that_cannot_be_deleted_only_logs(world, mocker):
    """UP-PKG-3: an ``OSError`` on delete is a WARNING, the download still works."""
    world.add()
    folder = cache.cache_dir()
    folder.mkdir(parents=True)
    stale = folder / "SethlansUnreal-1.0.0-UE5.8-Win64-0123456789abcdef.zip"
    stale.write_bytes(b"old")
    mocker.patch.object(Path, "unlink", side_effect=PermissionError("in use"))
    warning = mocker.patch.object(cache.logger, "warning")
    assert cache.get("5.8", "Win64", "1.2.3") is not None
    assert warning.call_count == 1
    assert stale.exists()


def test_a_changed_shared_module_gives_another_name_and_bytes(world, mocker, tmp_path):
    """UP-PKG-3: same version and source digest, changed ``core/tls_client.py``: another file, never the old one."""
    world.add()
    first = cache.get("5.8", "Win64", "1.2.3")
    core = tmp_path / "addon" / "core"
    shutil.copytree(blender_addon_build.addon_source_dir() / "core", core)
    tls = core / "tls_client.py"
    tls.write_bytes(tls.read_bytes() + b"# changed" + bytes([10]))
    mocker.patch.object(blender_addon_build, "addon_source_dir", return_value=core.parent)
    cache.reset()
    second = cache.get("5.8", "Win64", "1.2.3")
    assert second.path.name != first.path.name and second.sha256 != first.sha256
    assert second.path.read_bytes() != b"" and second.path.name.endswith(f"{second.sha256[:16]}.zip")
    assert not first.path.exists()
