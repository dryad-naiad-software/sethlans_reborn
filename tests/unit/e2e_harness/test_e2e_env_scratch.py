# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The e2e env builders keep every per-user location under the test's scratch root (#387).

Before #387 the manager env inherited the shell's per-user folders, so a
direct ``pytest tests/e2e`` could read or write the real per-user Sethlans
folder. Here the parent process looks like a developer's shell (every
per-user variable and path override set, pointing at a "real" profile);
each builder's env must point every location under the scratch root, and
what the product resolves from that env must land there too. The e2e
Caddy keeps its data and config under the per-user folders, so it must be
started with the manager's built env, not the pytest process's.
"""

import os
from pathlib import Path

import pytest

from sethlans_worker_agent import config, config_scenes, tls_setup
from shared import frozen_paths, settings_file
from tests.e2e import caddy_process, scratch_home, setup_harness
from tests.e2e.env_config import SECRET_VARS, build_caddy_env, build_manager_env, build_worker_env

CHECKED_VARS = scratch_home.PER_USER_VARS + scratch_home.INHERITED_PATH_VARS


def _manager_env(scratch):
    return build_manager_env(scratch / "db.sqlite3", scratch / "media", "KEY", "secret", 8080)


def _worker_env(scratch):
    return build_worker_env("KEY", "127.0.0.1", 8080, scratch / "worker_data")


def _manager_paths(scratch, env):
    """The paths the manager builder sets itself, which ``apply`` must not drop."""
    return {"media root": env.get("SETHLANS_MEDIA_ROOT"), "TLS folder": env.get("SETHLANS_TLS_DATA_DIR")}


def _worker_paths(scratch, env):
    return {"TLS folder": tls_setup.get_tls_dir()}


def _under(path, root):
    return Path(path).resolve().is_relative_to(root)


def _pretend_real_profile(monkeypatch, real):
    for name in CHECKED_VARS:
        monkeypatch.setenv(name, str(real / name))


@pytest.mark.parametrize("build, component, own_paths", [
    (_manager_env, "manager", _manager_paths),
    (_worker_env, "worker", _worker_paths),
], ids=["manager", "worker"])
def test_every_per_user_location_is_under_the_scratch_root(build, component, own_paths, tmp_path, monkeypatch):
    real, scratch = tmp_path / "real-profile", (tmp_path / "scratch").resolve()
    _pretend_real_profile(monkeypatch, real)

    env = build(scratch)

    for name in scratch_home.PER_USER_VARS:
        assert name in env, f"{name} is missing"
        assert _under(env[name], scratch), f"{name}={env[name]} is outside {scratch}"
    for name in scratch_home.INHERITED_PATH_VARS:
        assert name not in env or _under(env[name], scratch), f"{name}={env[name]} is outside {scratch}"

    for name in CHECKED_VARS:  # the subprocess's view, through the product's own resolution
        if name in env:
            monkeypatch.setenv(name, env[name])
        else:
            monkeypatch.delenv(name)
    resolved = {
        "settings folder": settings_file.get_settings_dir(),
        "settings file": settings_file.settings_path(),
        "data folder": frozen_paths.get_data_dir(component),
        "identity folder": frozen_paths.get_identity_dir(component),
        "home": Path(os.path.expanduser("~")),
        **own_paths(scratch, env),
    }
    outside = {what: path for what, path in resolved.items() if not path or not _under(path, scratch)}
    assert not outside, f"outside {scratch}: {outside}"


@pytest.mark.parametrize("build", [
    lambda tmp: _worker_env(tmp / "scratch"),
    lambda tmp: setup_harness.WORKER_ENV,  # the launcher-started worker of the setup e2e tests
], ids=["build_worker_env", "setup_harness"])
def test_e2e_workers_keep_the_lowest_scene_reserve(tmp_path, build):
    """#441: e2e workers must not depend on the runner's free disk; the worker accepts the value (no fallback)."""
    env = build(tmp_path)

    def from_env(section, key, default):
        return env.get(config._env_var_name(section, key), default)

    assert config_scenes.load(from_env)["MIN_FREE_GB"] == 1


class _StartedCaddy:
    pid = 1

    def __init__(self, argv, **kwargs):
        self.env = kwargs.get("env")
        for handle in (kwargs["stdout"], kwargs["stderr"]):  # the temp log files start_caddy opened
            handle.close()
            Path(handle.name).unlink()


def test_caddy_starts_with_the_scratch_env_and_no_manager_secrets(tmp_path, monkeypatch):
    """#387: Caddy gets scratch per-user folders and no secret, also one the test process's env holds (CI)."""
    real, scratch = tmp_path / "real-profile", (tmp_path / "scratch").resolve()
    _pretend_real_profile(monkeypatch, real)
    for name in SECRET_VARS:
        monkeypatch.setenv(name, "a-secret-from-the-callers-environment")
    manager_env = _manager_env(scratch)
    data = Path(manager_env["SETHLANS_MANAGER_DATA_DIR"])
    monkeypatch.setattr(caddy_process, "_find_caddy_binary", lambda: data / "caddy.exe")
    monkeypatch.setattr(caddy_process.subprocess, "Popen", _StartedCaddy)

    proc = caddy_process.start_caddy(
        manager_data_dir=data, public_tls_port=8443, waitress_public_port=8090,
        waitress_internal_port=8088, loopback_plaintext_port=8089,
        cert_path=data / "tls" / "cert.pem", key_path=data / "tls" / "key.pem", env=build_caddy_env(manager_env))

    assert proc.env is not None, "Caddy inherited the pytest process's environment"
    outside = {name: proc.env.get(name) for name in scratch_home.PER_USER_VARS
               if not proc.env.get(name) or not _under(proc.env[name], scratch)}
    assert not outside, f"Caddy's per-user folders outside {scratch}: {outside}"
    leaked = sorted(name for name in proc.env if name.upper() in SECRET_VARS)
    assert not leaked, f"secrets passed to Caddy: {leaked}"
