# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The real Unreal E2E on a system that is not Windows (#749): which project it
renders, where the share is, how the pins are made, and which left-over
programs and listeners it finds. Unreal itself never runs here.
"""

import hashlib
import json
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import posix_facts, system_gate
from shared.unreal.overlay_digest import compute_overlay_digest
from tests._unreal_system import pin_system
from tests.e2e import (
    unreal_e2e_config,
    unreal_e2e_pins,
    unreal_e2e_project,
    unreal_e2e_system,
    unreal_isolation,
    unreal_network_watch,
    unreal_per_card_config,
    unreal_pm_config,
)

CACHE = "/data/farm/cache"


class FakeProcess:
    """What the checks ask of a psutil process."""

    def __init__(self, pid, image, *arguments):
        self.pid, self.image, self.arguments = pid, image, list(arguments)

    def exe(self):
        return self.image

    def name(self):
        return self.image.rsplit("/", 1)[-1][:15]  # as Linux reports it

    def cmdline(self):
        return [self.image, *self.arguments]

    def cwd(self):
        raise psutil.AccessDenied(self.pid)

    def is_running(self):
        return True

    def net_connections(self, kind):
        return []


FARM_ZEN = FakeProcess(11, "/opt/ue/Engine/Binaries/Linux/zenserver", "--data-dir", f"{CACHE}/zen/data")
OWN_ZEN = FakeProcess(12, "/opt/ue/Engine/Binaries/Linux/zenserver", "--data-dir", "/home/artist/zen")
SHADERS = FakeProcess(13, "/opt/ue/Engine/Binaries/Linux/ShaderCompileWorker", f"{CACHE}/ueprofile/tmp/1/")


@pytest.fixture
def linux(monkeypatch):
    """The worker's table and the test helpers see Linux; three programs run, one of them the user's own Zen."""
    pin_system(monkeypatch, "linux")
    monkeypatch.setattr(unreal_e2e_system, "is_windows", lambda: False)
    monkeypatch.setattr(psutil, "process_iter", lambda attrs=None: iter([FARM_ZEN, OWN_ZEN, SHADERS]))


def test_another_project_replaces_only_the_values_it_names(tmp_path):
    """#749: the sample project hangs some graphics drivers, so another project can take its place."""
    path = tmp_path / "project.json"
    path.write_text(json.dumps({"archive": "small.zip", "overlay": None}), encoding="utf-8")
    values = unreal_e2e_project.load({unreal_e2e_project.PROJECT_ENV: str(path)})
    assert (values["archive"], values["overlay"]) == ("small.zip", None)
    assert values["frame"] == unreal_e2e_project.POC["frame"]


def test_a_mistyped_key_is_an_error(tmp_path):
    """A typing mistake must not render the sample project instead of the wanted one."""
    path = tmp_path / "project.json"
    path.write_text('{"achive": "small.zip"}', encoding="utf-8")
    with pytest.raises(ValueError, match="achive"):
        unreal_e2e_project.load({unreal_e2e_project.PROJECT_ENV: str(path)})


def test_pins_are_made_from_the_folder_that_stands_for_the_share(linux, monkeypatch, tmp_path):
    """``manage.py unreal_fingerprint`` opens a UNC path, which only Windows can."""
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "small.zip").write_bytes(b"zip")
    (tmp_path / "fixes").mkdir()
    (tmp_path / "fixes" / "a.ini").write_bytes(b"a")
    monkeypatch.setenv(unreal_e2e_system.SHARE_FOLDER_ENV, str(tmp_path))
    share = r"\\server\share"
    assert unreal_e2e_pins.fingerprint({}, share, "in/small.zip") == hashlib.sha256(b"zip").hexdigest()
    assert unreal_e2e_pins.fingerprint({}, share, "fixes") == compute_overlay_digest(tmp_path / "fixes").digest


def test_a_system_the_worker_does_not_render_on_is_skipped_with_its_reason(monkeypatch):
    """UL-ENG-4: the worker's own gate decides. macOS is closed, and so is Linux as root; any other Linux is open."""
    monkeypatch.setenv(unreal_e2e_config.OPT_IN_ENV, "1")
    monkeypatch.setattr(unreal_e2e_config, "SHARE", "")
    pin_system(monkeypatch, "darwin")
    assert "not available on macOS" in unreal_e2e_config.unreal_skip_reason()
    pin_system(monkeypatch, "linux")
    monkeypatch.setattr(posix_facts, "current", SimpleNamespace(euid=lambda: 0))
    assert unreal_e2e_config.unreal_skip_reason() == system_gate.ROOT_REASON
    monkeypatch.setattr(posix_facts, "current", SimpleNamespace(euid=lambda: 1000))
    assert unreal_e2e_config.SHARE_ENV in unreal_e2e_config.unreal_skip_reason()


def test_left_overs_are_told_by_image_and_never_the_users_own_zen(linux, monkeypatch):
    """#641, #753: Linux cuts names to 15 characters, and the user's Zen runs from the same file as the farm's."""
    monkeypatch.setattr(psutil, "wait_procs", lambda procs, timeout: ([], procs))
    assert unreal_isolation.orphans_of(CACHE) == ["zenserver (11)", "shadercompileworker (13)"]


def test_a_zen_outside_the_workers_tree_is_watched(linux, monkeypatch):
    """#753: Zen starts in a session of its own there, so it is no child of the worker."""
    class Worker:
        def __init__(self, pid):
            self.pid = pid

        def children(self, recursive):
            return [SHADERS]

    monkeypatch.setattr(psutil, "Process", Worker)
    looked_at = []
    monkeypatch.setattr(FakeProcess, "net_connections", lambda self, kind: looked_at.append(self.pid) or [])
    monkeypatch.setattr(unreal_network_watch, "_trace_server_pids", set)
    watch = unreal_network_watch.FarmNetworkWatch(1, CACHE)
    watch.sample()
    assert watch.seen == {"zenserver", "shadercompileworker"} and looked_at == [13, 11]


def test_the_users_folders_are_those_of_the_running_system(linux, tmp_path):
    """A Linux run compared empty Windows paths before, so it could not see a changed home."""
    folders = unreal_e2e_system.user_dirs({"HOME": str(tmp_path)})
    assert folders["~/.config/Epic"] == tmp_path / ".config/Epic"
    assert all(path.is_relative_to(tmp_path) for path in folders.values())


@pytest.mark.parametrize("folder", [".config/Epic", "UnrealEngine"])
def test_a_file_in_the_workers_own_home_is_an_isolation_break(folder, linux, tmp_path, monkeypatch):
    """#749: Unreal finds its folders through HOME, and the test's worker has another HOME than the user."""
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setattr(unreal_isolation, "artist_zen_listening", lambda: False)
    archive = tmp_path / "project.zip"
    archive.write_bytes(b"zip")
    worker_home = tmp_path / "worker_data" / "home"

    def snapshot():
        return unreal_isolation.take_snapshot(tmp_path / "unused.reg", archive, worker_home)
    before = snapshot()
    written = worker_home / folder / "Engine.ini"
    written.parent.mkdir(parents=True)
    written.write_text("[Core]")
    assert unreal_isolation.snapshot_differences(before, before) == []
    assert unreal_isolation.snapshot_differences(before, snapshot()) == [
        f"worker HOME/{folder}: 1 added, e.g. ['Engine.ini']"]


@pytest.mark.parametrize("choose", [unreal_per_card_config.choose_cards, unreal_pm_config.kind_groups])
def test_cards_without_dxgi_numbers_are_not_reported_as_missing(choose):
    """#749: on Linux both tests were skipped with "found none" although two graphics cards were there."""
    cards = [SimpleNamespace(key=f"pci:0000:0{number}:00.0", dxgi_index=None) for number in (1, 3)]
    chosen, reason = choose({}, probe=lambda: cards)
    assert chosen is None
    assert "Windows only" in reason and "found none" not in reason
