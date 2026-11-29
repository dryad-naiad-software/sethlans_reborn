# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The real launcher from source with ``--setup-file`` and ``--remove-data`` (FR-UA-5, -8, FR-LN-7, FR-IN-5).

Each test runs ``launcher/run_launcher.py`` as a real process in the test's
own folders (``setup_process.child_env``: no ``SETHLANS_*`` variable of
the test process, ``LOCALAPPDATA`` and ``SETHLANS_SETTINGS_DIR`` under
the test's folder). Unattended setup runs its real ``run_manager --setup
--answers`` child on SQLite; answers and secret files are owner-only in
an owner-only folder (FR-UA-3). Only the processes started here are
ended (``setup_process.end_tree``).
"""
import json
import subprocess
import sys

import pytest

from launcher.single_instance import acquire_single_instance_lock, release_lock
from launcher.unattended import ALREADY_RUNNING
from shared import owner_only_acl
from shared.data_removal import FOREIGN
from shared.settings_file import read_settings, setup_finished
from tests.integration.manager.setup_mode.answers_process import secret_folder, write_secret
from tests.integration.manager.setup_mode.setup_process import (
    ADMIN_PASSWORD, REPO_ROOT, child_env, distinct_free_ports, end_tree, free_port,
)
from tests.unit._off_system_tmp import off_system_tmp_path_fixture

LAUNCHER = REPO_ROOT / "launcher" / "run_launcher.py"
RUN_TIMEOUT_S = 120.0
UNFINISHED = b"[setup]\nversion = 1\n"  # a Sethlans settings file, setup not finished

tmp_path = off_system_tmp_path_fixture()
pytestmark = pytest.mark.timeout(240, method="thread")


@pytest.fixture
def settings_dir(tmp_path):
    return tmp_path / "settings"


def _launcher(tmp_path, settings_dir, *args, extra=None) -> subprocess.CompletedProcess:
    public, internal = distinct_free_ports(2)
    env = child_env(tmp_path, settings_dir, {
        "SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC": str(public),
        "SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL": str(internal),
        "PYTHONIOENCODING": "utf-8", **(extra or {}),
    })
    proc = subprocess.Popen(  # nosec B603 - fixed argv
        [sys.executable, str(LAUNCHER), *args], cwd=str(REPO_ROOT), env=env,
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        out, err = proc.communicate(timeout=RUN_TIMEOUT_S)
    finally:
        end_tree(proc)
    return subprocess.CompletedProcess(proc.args, proc.returncode, out.decode("utf-8", "replace"),
                                       err.decode("utf-8", "replace"))


def _manager_answers(tmp_path, data_root):
    secrets = secret_folder(tmp_path)
    password = write_secret(secrets / "admin-password.txt", ADMIN_PASSWORD.encode() + b"\n")
    return write_secret(secrets / "answers.ini", (
        f"[setup]\nmode = manager\n[paths]\ndata_dir = {data_root}\n"
        f"[server]\nhost = 127.0.0.1\nport = {free_port()}\n"
        f"[admin]\nusername = farmadmin\npassword_file = {password}\n").encode())


def test_setup_only_saves_writes_the_result_and_starts_nothing(tmp_path, settings_dir, data_root):
    """FR-UA-5, -8, FR-LN-7: --setup-file --setup-only saves a manager-mode setup through the
    real setup child (the launcher hands it the SETHLANS_SETUP_* value), writes the result
    file and the log, and exits 0 with no Caddy, setup token or tray state."""
    answers = _manager_answers(tmp_path, data_root)
    result = tmp_path / "result.json"

    done = _launcher(tmp_path, settings_dir, "--setup-file", str(answers), "--setup-only",
                     "--setup-result", str(result), extra={"SETHLANS_SETUP_ADMIN_EMAIL": "a@example.com"})

    assert done.returncode == 0, done.stdout + done.stderr
    assert json.loads(result.read_text(encoding="utf-8")) == {"ok": True, "mode": "manager", "errors": []}
    assert owner_only_acl.verify_owner_only(result)
    ini = settings_dir / "sethlans.ini"
    assert setup_finished(ini) == "manager"
    assert read_settings(ini)["first_admin"]["email"] == "a@example.com"
    assert (settings_dir / "logs" / "unattended-setup.log").is_file()
    for never in ("setup/setup_token", "setup/launcher_state.json", "manager/caddy/Caddyfile"):
        assert not (settings_dir / never).exists(), never


@pytest.mark.parametrize("args", [
    pytest.param(("--setup-file", "answers.ini", "--setup-only", "--setup-result"), id="setup-file"),
    pytest.param(("--remove-data",), id="remove-data"),
])
def test_refused_while_another_launcher_holds_the_lock(tmp_path, settings_dir, args):
    """8b security W4, FR-UA-5, FR-IN-5: while a launcher holds this account's lock, neither
    unattended setup nor data removal runs: exit 2, nothing written or removed."""
    owner_only_acl.create_owner_only_dir(settings_dir)
    ini = settings_dir / "sethlans.ini"
    ini.write_bytes(UNFINISHED)
    result = tmp_path / "result.json"
    lock = acquire_single_instance_lock(settings_dir)
    try:
        done = _launcher(tmp_path, settings_dir, *args, *((str(result),) if args[0] == "--setup-file" else ()))
    finally:
        release_lock(lock)

    assert done.returncode == 2, done.stdout + done.stderr
    assert ini.read_bytes() == UNFINISHED
    assert not (settings_dir / "logs").exists()  # 8c review item 9: a refused launcher makes no logs/
    if args[0] == "--setup-file":
        assert json.loads(result.read_text(encoding="utf-8"))["errors"] == [ALREADY_RUNNING]


def test_remove_data_removes_the_sethlans_names_and_keeps_a_foreign_file(tmp_path, settings_dir):
    """FR-IN-5, AC-18, owner decision 2a: in the default layout (data in the settings folder)
    the Sethlans names go (the held lock file last), a foreign file and so the folder stay, and
    what stayed is listed on stdout and in the result file (8c review item 5)."""
    owner_only_acl.create_owner_only_dir(settings_dir)
    (settings_dir / "sethlans.ini").write_text("[setup]\nversion = 1\nmode = worker\n", encoding="utf-8")
    for folder in ("setup", "logs", "worker"):
        owner_only_acl.create_owner_only_dir(settings_dir / folder)
    (settings_dir / "setup" / "launcher_state.json").write_text("{}", encoding="utf-8")
    (settings_dir / "worker" / "config.json").write_text("{}", encoding="utf-8")
    (settings_dir / "holiday.jpg").write_bytes(b"x")

    result = tmp_path / "removal.json"

    done = _launcher(tmp_path, settings_dir, "--remove-data", "--remove-data-result", str(result))

    assert done.returncode == 0, done.stdout + done.stderr
    assert sorted(path.name for path in settings_dir.iterdir()) == ["holiday.jpg"]
    assert f"[LEFT] {settings_dir / 'holiday.jpg'}: " in done.stdout
    removal = json.loads(result.read_text(encoding="utf-8"))
    assert removal["ok"] is True and removal["errors"] == []
    assert [str(settings_dir / "holiday.jpg"), FOREIGN] in removal["left"]
    assert str(settings_dir / ".launcher.lock") in removal["removed"]
