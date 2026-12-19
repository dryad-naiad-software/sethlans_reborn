# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The answers file, environment, ports and command line of the frozen install smoke
(``tools/_install_smoke_files.py``, ``tools/install_smoke.py``).

The smoke runs the frozen launcher with ``--setup-file`` only in CI
(FR-IN-4, FR-UA-5, -8); these tests pin the pieces it builds on: an
answers file the real 8b schema accepts, a launcher that finds its
settings folder the installed way inside the scratch folder (never the
real one), and the interface the build scripts call.
"""
import os
import pathlib
import sys

import pytest

import _install_smoke_files as files
import install_smoke
from sethlans_manager.setup_mode import answers
from shared import settings_file

HASH = "pbkdf2_sha256$1000000$salt$hash"


def test_answers_text_passes_the_real_answers_schema(tmp_path):
    """FR-UA-1, -2, -7: manager_worker on SQLite, the admin by hash only, no card, and the worker
    page password by an absolute *_file; ``answers.parse`` (the 8b schema) finds no problem."""
    secret = tmp_path / "secrets" / "ui-password.txt"
    text = files.answers_text(tmp_path / "Sethlans", 50123, HASH, secret)

    values, problems = answers.parse(text.encode("utf-8"))

    assert problems == []
    assert values["setup"] == {"mode": "manager_worker"}
    assert pathlib.Path(values["paths"]["data_dir"]) == tmp_path / "Sethlans"
    assert values["server"] == {"host": "127.0.0.1", "port": "50123"}
    assert set(values["admin"]) == {"username", "email", "password_hash"} and values["admin"]["password_hash"] == HASH
    assert values["worker"]["cards"] == "none" and "ui_password" not in values["worker"]
    assert pathlib.Path(values["worker"]["ui_password_file"]) == secret


def test_launcher_env_leaves_the_settings_folder_to_the_installed_default(tmp_path, monkeypatch):
    """FR-IN-4: no SETHLANS_SETTINGS_DIR (or other SETHLANS_* of ours), so the
    launcher resolves the installed default, which ``settings_folder`` names, under the scratch
    per-user folders; every port is handed over, and the Blender fetch is off."""
    ports = {name: 40000 + index for index, name in enumerate(files.PORT_ENV)}
    base = {"PATH": os.environ.get("PATH", ""), "SETHLANS_SETTINGS_DIR": "/real", "XDG_DATA_HOME": "/real/xdg"}

    env = files.launcher_env(base, tmp_path, ports)

    assert not {"SETHLANS_SETTINGS_DIR", "SETHLANS_SETTINGS_FILE", "SETHLANS_SETUP_PORT", "XDG_DATA_HOME"} & set(env)
    assert {name: env[name] for name in files.PORT_ENV} == {name: str(port) for name, port in ports.items()}
    assert env["SETHLANS_DISABLE_RELEASE_FETCH"] == "1"
    for name in ("SETHLANS_SETTINGS_DIR", "SETHLANS_SETTINGS_FILE", "XDG_DATA_HOME"):
        monkeypatch.delenv(name, raising=False)
    for name in ("LOCALAPPDATA", "HOME", "USERPROFILE"):
        monkeypatch.setenv(name, env[name])
    assert settings_file.get_settings_dir() == files.settings_folder(tmp_path, sys.platform)


@pytest.mark.parametrize("asked", [0, 50005], ids=["free", "given"])
def test_pick_ports_are_distinct_and_keep_the_given_manager_port(mocker, asked):
    """FR-UA-8 (the launcher reaches RUNNING on the answers file's port): --manager-port 0 picks a free
    port, a given one is used, and no other port the children bind is it."""
    mocker.patch.object(files, "free_ports", return_value=list(range(50000, 50000 + len(files.PORT_ENV) + 3)))

    port, ports = files.pick_ports(asked)

    assert (port == asked) if asked else port not in ports.values()
    assert set(ports) == set(files.PORT_ENV) and len(set(ports.values()) | {port}) == len(files.PORT_ENV) + 1


@pytest.mark.parametrize("present, found", [
    (["run_launcher", "sethlans"], "run_launcher"),
    (["sethlans"], "sethlans"),
    ([], None),
], ids=["pyinstaller", "macos-app", "missing"])
def test_launcher_cmd_finds_run_launcher_or_the_app_executable(tmp_path, present, found):
    """FR-IN-4: the launcher of dist/launcher, or Sethlans.app/Contents/MacOS/sethlans; none is named."""
    suffix = ".exe" if sys.platform == "win32" else ""
    for name in present:
        (tmp_path / f"{name}{suffix}").write_bytes(b"")
    if found is None:
        with pytest.raises(FileNotFoundError, match="run_launcher"):
            files.launcher_cmd(tmp_path, sys.platform)
    else:
        assert files.launcher_cmd(tmp_path, sys.platform) == [str(tmp_path / f"{found}{suffix}")]


def test_parse_args_matches_setup_smoke_and_defaults_the_launcher_dir(tmp_path):
    """FR-IN-4: the build scripts call --bin-root DIR (as setup_smoke) and, for the macOS app,
    --launcher-dir; it defaults to <bin-root>/launcher."""
    args = install_smoke.parse_args(["--bin-root", str(tmp_path)])
    assert (args.bin_root, args.launcher_dir, args.manager_port) == (tmp_path.resolve(), tmp_path.resolve() / "launcher", 0)
    app = tmp_path / "Sethlans.app" / "Contents" / "MacOS"
    assert install_smoke.parse_args(["--bin-root", str(tmp_path), "--launcher-dir", str(app)]).launcher_dir == app.resolve()


@pytest.mark.parametrize("argv", [[], ["--bin-root", "x", "--manager-port", "70000"]], ids=["no-bin-root", "bad-port"])
def test_parse_args_refuses(argv):
    """FR-IN-4: a build script that leaves out --bin-root, or gives a port that is no port number,
    gets a usage error (exit 2) before anything starts."""
    with pytest.raises(SystemExit) as raised:
        install_smoke.parse_args(argv)
    assert raised.value.code == 2


def test_launcher_env_skips_the_login_entry(tmp_path):
    """FR-AL-3: the smoke's launcher gets SETHLANS_LOGIN_START=skip, so it writes no login entry."""
    ports = {name: 40000 + index for index, name in enumerate(files.PORT_ENV)}

    assert files.launcher_env({}, tmp_path, ports)["SETHLANS_LOGIN_START"] == "skip"
