# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for :mod:`launcher.child_env` (FR-LN-7, FR-SF-1)."""

from __future__ import annotations

import os
from pathlib import Path

from launcher import child_env
from shared import start_failure
from tests.unit._packed_program import packed_linux  # noqa: F401 - fixture

SECRETS = {
    "SETHLANS_SETUP_ADMIN_PASSWORD": "pw",
    "SETHLANS_ADMIN_PASSWORD": "pw2",
    "SETHLANS_ADMIN_PASSWORD_FILE": "/run/secrets/pw",
    "SETHLANS_ADMIN_USERNAME": "admin",
    "SETHLANS_TRAY_IPC_SECRET": "tray-secret",
}


def _set_secrets(monkeypatch):
    for name, value in SECRETS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("sethlans_setup_mixed_case", "x")
    monkeypatch.setenv("SETHLANS_MANAGER_PORT", "8080")


def _secret_names(env) -> set:
    return {name for name in env if name.upper() in SECRETS or name.upper().startswith("SETHLANS_SETUP_")}


def test_prepare_scrubs_secrets_once_and_exports_the_settings_location(monkeypatch, settings_dir):
    """FR-LN-7: the setup secrets leave the launcher's own environment at start
    (so Caddy and every child inherit none) and are handed back for the
    ``--answers`` child: all of ``SETHLANS_SETUP_*`` and ``SETHLANS_ADMIN_*``
    (a stray ``SETHLANS_ADMIN_USERNAME`` would fail every first start with
    exit 11) and the tray's IPC secret; FR-SF-1: both settings variables are
    exported, absolute."""
    _set_secrets(monkeypatch)

    removed = child_env.prepare_launcher_environment()

    assert {name.upper() for name in removed} == set(SECRETS) | {"SETHLANS_SETUP_MIXED_CASE"}
    assert removed["SETHLANS_ADMIN_PASSWORD"] == "pw2"
    assert not _secret_names(os.environ)
    assert os.environ["SETHLANS_MANAGER_PORT"] == "8080"
    assert Path(os.environ["SETHLANS_SETTINGS_FILE"]) == settings_dir / "sethlans.ini"
    assert Path(os.environ["SETHLANS_SETTINGS_DIR"]) == settings_dir
    assert Path(os.environ["SETHLANS_SETTINGS_FILE"]).is_absolute()


def test_child_env_scrubs_again_then_adds_extra(monkeypatch, settings_dir):
    """FR-LN-7: a secret put back after start never reaches a child, while the
    launcher's own ``extra`` (``SETHLANS_SETUP_PORT``) is added after the scrub."""
    _set_secrets(monkeypatch)

    env = child_env.child_env({"SETHLANS_SETUP_PORT": "8081"})

    assert _secret_names(env) == {"SETHLANS_SETUP_PORT"}
    assert env["SETHLANS_SETUP_PORT"] == "8081"
    assert Path(env["SETHLANS_SETTINGS_DIR"]) == settings_dir
    assert "SETHLANS_SETUP_ADMIN_PASSWORD" in os.environ  # the copy is scrubbed, not the parent


def test_caddy_inherits_the_scrubbed_environment(monkeypatch, mocker, settings_dir, tmp_path):
    """FR-LN-7: Caddy is spawned with the parent's environment, so after the
    start-up scrub it carries no setup secret."""
    from shared.caddy_supervisor import process

    _set_secrets(monkeypatch)
    child_env.prepare_launcher_environment()
    popen = mocker.patch.object(process.subprocess, "Popen")
    mocker.patch.object(process, "_attach_to_windows_job")

    process.spawn(tmp_path / "caddy", tmp_path / "Caddyfile", env={"SETHLANS_MANAGER_CADDY_PUBLIC_TLS_PORT": "8080"})

    env = popen.call_args.kwargs["env"]
    assert not _secret_names(env)
    assert env["SETHLANS_MANAGER_CADDY_PUBLIC_TLS_PORT"] == "8080"


def test_the_launcher_takes_its_bundle_out_of_its_environment(packed_linux, settings_dir):  # noqa: F811
    """#831: ``webbrowser`` hands the launcher's own environment to the browser."""
    child_env.prepare_launcher_environment()

    assert os.environ["LD_LIBRARY_PATH"] == packed_linux.user


def test_the_proxy_secret_reaches_the_manager_and_caddy_but_no_other_child(monkeypatch, mocker, tmp_path, settings_dir):
    """#420: Caddy inherits the launcher's environment and the manager gets the secret through its
    own extra; the worker, the tray and every other child get a scrubbed copy without it."""
    from launcher import components
    from shared import proxy_trust
    from shared.caddy_supervisor import process

    monkeypatch.setenv(proxy_trust.SECRET_ENV, "per-start")
    assert proxy_trust.SECRET_ENV not in child_env.child_env()
    assert child_env.child_env({"X": "1"}).get("X") == "1"

    popen = mocker.patch.object(components.subprocess, "Popen")
    mocker.patch.object(components, "find_component_exe", return_value=tmp_path / "run_x.py")
    mocker.patch.object(components, "is_frozen", return_value=False)
    components.start_worker(tmp_path / "w.log")
    assert proxy_trust.SECRET_ENV not in popen.call_args.kwargs["env"]
    components.start_manager(tmp_path / "m.log")
    assert popen.call_args.kwargs["env"][proxy_trust.SECRET_ENV] == "per-start"

    caddy_popen = mocker.patch.object(process.subprocess, "Popen")
    mocker.patch.object(process, "_attach_to_windows_job")
    process.spawn(tmp_path / "caddy", tmp_path / "Caddyfile", env={"A": "1"})
    assert caddy_popen.call_args.kwargs["env"][proxy_trust.SECRET_ENV] == "per-start"


def test_an_inherited_start_reason_file_is_scrubbed(monkeypatch, settings_dir):
    """#359: only the launcher names a child's reason file; one from the launcher's own environment
    never reaches a child."""
    monkeypatch.setenv(start_failure.REASON_FILE_ENV, "elsewhere.json")

    assert start_failure.REASON_FILE_ENV not in child_env.child_env()


def test_an_inherited_launcher_pid_is_scrubbed(monkeypatch, settings_dir):
    """#610: only the launcher names itself to a child; a PID it inherited reaches none, Caddy included."""
    monkeypatch.setenv("SETHLANS_LAUNCHER_PID", "4242")

    child_env.prepare_launcher_environment()

    assert "SETHLANS_LAUNCHER_PID" not in os.environ
    assert "SETHLANS_LAUNCHER_PID" not in child_env.child_env()
