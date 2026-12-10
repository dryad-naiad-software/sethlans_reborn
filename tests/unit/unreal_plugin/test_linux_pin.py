# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UP-BLD-2 and UP-BLD-4: the Linux pin, its toolchain log line, the build tool's Linux isolation and the editor."""
import copy
import json
import os

import pytest

from sethlans_worker_agent.unreal_executor import user_state
from tests.unit.unreal_plugin._build_fakes import REPO
from tools.unreal_plugin_builder import linux_env, load_test, toolchains, uat
from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused

FILE = REPO / "unreal_plugin" / "toolchains.json"
LINUX = toolchains.pinned(toolchains.load(FILE), "5.8", "Linux")
CLANG_LINE = ("Using Clang compiler 20.1.8 (/opt/UE_5.8/Engine/Extras/ThirdPartyNotUE/SDKs/HostLinux/"
              "Linux_x64/v26_clang-20.1.8-rockylinux8/x86_64-unknown-linux-gnu/bin/clang++)")
OTHER_CLANG_LINE = CLANG_LINE.replace("20.1.8", "19.1.0")
WINDOWS_VARS = ("USERPROFILE", "LOCALAPPDATA", "APPDATA", "HOMEDRIVE", "HOMEPATH", "TEMP", "TMP")


def test_the_linux_entry_loads_with_the_probe_values():
    """UP-BLD-2: the Linux pin from the probe run."""
    assert (LINUX.engine_build, LINUX.toolchain, LINUX.debug_suffixes) == (
        "5.8.4-58902052", {"clang": "20.1.8", "clang_sdk": "v26_clang-20.1.8-rockylinux8"}, (".debug", ".sym"))


def test_toolchain_keys_must_match_the_platforms_pattern_keys(tmp_path):
    """UP-BLD-2: a Linux entry with the Visual Studio keys is refused."""
    data = json.loads(FILE.read_text(encoding="utf-8"))
    data["series"]["5.8"]["Linux"]["toolchain"] = copy.deepcopy(data["series"]["5.8"]["Win64"]["toolchain"])
    path = tmp_path / "toolchains.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(BuildRefused, match="toolchain keys must be"):
        toolchains.load(path)


def test_the_clang_line_of_the_probe_passes_and_a_different_second_line_fails():
    """UP-BLD-2: whole-line, exactly-one-distinct-line rule."""
    toolchains.check_toolchain(f"x\n{CLANG_LINE}\n{CLANG_LINE}\n", "Linux", LINUX)
    with pytest.raises(BuildFailed, match="different toolchain lines"):
        toolchains.check_toolchain(f"{CLANG_LINE}\n{OTHER_CLANG_LINE}\n", "Linux", LINUX)
    with pytest.raises(BuildFailed, match="clang is 19.1.0"):
        toolchains.check_toolchain(f"{OTHER_CLANG_LINE}\n", "Linux", LINUX)


def test_linux_env_makes_the_folders_and_file_and_returns_the_six_variables(tmp_path):
    """UP-BLD-4: the folders exist, ``xdg-user-dir``'s file is written, the variables are inside the profile."""
    profile = str(tmp_path / "profile")
    linux_env.prepare(profile)
    env = linux_env.isolation_env(profile)
    assert set(env) == {"HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME"}
    assert all(os.path.isabs(v) and os.path.isdir(v) for v in env.values())
    home = os.path.join(profile, "home")
    assert env["XDG_CONFIG_HOME"] == os.path.join(home, ".config") and os.path.isdir(os.path.join(home, "Documents"))
    with open(os.path.join(home, ".config", "user-dirs.dirs"), encoding="utf-8", newline="") as fh:
        assert fh.read() == 'XDG_DOCUMENTS_DIR="$HOME/Documents"\n'


def test_check_env_refuses_a_missing_or_different_variable(tmp_path):
    """UP-BLD-4: all six must be present and equal."""
    profile = str(tmp_path / "profile")
    good = linux_env.isolation_env(profile)
    linux_env.check_env(good, profile)
    for name in good:
        missing = {k: v for k, v in good.items() if k != name}
        with pytest.raises(user_state.IsolationError, match=name):
            linux_env.check_env(missing, profile)
        with pytest.raises(user_state.IsolationError, match=name):
            linux_env.check_env(dict(good, **{name: "/home/user"}), profile)


def test_build_env_on_linux_sets_the_six_and_none_of_the_windows_seven(tmp_path):
    """UP-BLD-4: no Windows variable; the real home does not leak in."""
    profile = str(tmp_path / "profile")
    env = uat.build_env(profile, tmp_path / "uba", "Linux",
                        base_env={"HOME": "/home/user", "XDG_CONFIG_HOME": "/home/user/.config", "PATH": "/usr/bin",
                                  "LINUX_MULTIARCH_ROOT": "/opt/sdk", "LINUX_ROOT": "/opt/sdk"})
    assert {k: env[k] for k in linux_env.VARS} == linux_env.isolation_env(profile)
    assert not any(name in env for name in WINDOWS_VARS)
    assert "LINUX_MULTIARCH_ROOT" not in env and "LINUX_ROOT" not in env  # UBT picks its clang by them
    assert env["UBA_ROOT"] == str(tmp_path / "uba")


def test_build_env_refuses_a_platform_with_no_isolation(tmp_path):
    """UP-BLD-4: a Mac build is refused."""
    with pytest.raises(BuildRefused, match="no isolation for Mac yet"):
        uat.build_env(str(tmp_path / "profile"), tmp_path / "uba", "Mac")


def test_the_linux_editor_binary_is_unreal_editor(tmp_path):
    """UP-BLD-4: no ``-Cmd`` variant on Linux."""
    argv = load_test.editor_argv("/opt/UE_5.8", "Linux", "p.uproject", "check.py", "e.log", tmp_path / "cache", 8701)
    assert argv[0].replace("\\", "/") == "/opt/UE_5.8/Engine/Binaries/Linux/UnrealEditor"
