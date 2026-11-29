# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``run_manager --setup --answers <file>`` as a real process (FR-SM-6, FR-UA-1..7, owner decision 2026-11-29 b).

Each run is a real setup-mode child on SQLite in the test's own folders
(``answers_process``). The ``manager`` mode needs no worker program; the
worker modes use the fake worker program of the setup page tests
(``_fake_worker_cli.py``), which records each ``--setup-apply`` request.
Answers and secret files are owner-only (FR-UA-3); the trust rules
themselves are tested in ``tests/integration/shared``.
"""
import hashlib
import json

import pytest
from django.contrib.auth.hashers import check_password

from shared.settings_file import read_settings, remove_key, setup_finished
from tests.integration.frontend._setup_page_browser import CARD_A, CARD_B, ENROLLED, FakeWorkerCli

from .answers_process import hash_password, run_answers, secret_folder, write_secret
from .setup_process import ADMIN_PASSWORD, free_port

WORKER_PASSWORD = "Plain-Worker-Page-5d1a9c3e"
ENROLLMENT_KEY = "4F9XK2PBQ7M3N8RT"

pytestmark = pytest.mark.timeout(240, method="thread")


@pytest.fixture
def settings_dir(tmp_path):
    return tmp_path / "settings"


@pytest.fixture
def secrets(tmp_path):
    return secret_folder(tmp_path)


def _everything_written(*roots) -> bytes:
    return b"\n".join(path.read_bytes() for root in roots if root.exists() for path in root.rglob("*")
                      if path.is_file())


class TestManagerMode:

    def test_saves_hash_only_records_the_file_and_skips_after(self, tmp_path, settings_dir, secrets, data_root):
        """FR-SM-6, FR-UA-1, -4, -6, decision b: an answers file (password from a *_file, email from the env)
        finishes setup with only a hash written; the answers file is untouched; answers_used records it;
        a second run skips (finished), and after a Reset the same file is still not applied again."""
        password_file = write_secret(secrets / "admin-password.txt", ADMIN_PASSWORD.encode() + b"\n")
        answers = write_secret(secrets / "answers.ini", (
            f"[setup]\nmode = manager\n[paths]\ndata_dir = {data_root}\n"
            f"[server]\nhost = 127.0.0.1\nport = {free_port()}\n"
            f"[admin]\nusername = farmadmin\npassword_file = {password_file}\n").encode())
        before = answers.read_bytes()

        first = run_answers(tmp_path, settings_dir, answers, extra_env={"SETHLANS_SETUP_ADMIN_EMAIL": "a@example.com"})

        assert first.code == 0, first.stderr
        assert first.result == {"ok": True, "mode": "manager", "errors": []}
        ini_path = settings_dir / "sethlans.ini"
        assert setup_finished(ini_path) == "manager"
        admin = read_settings(ini_path)["first_admin"]
        assert (admin["username"], admin["email"]) == ("farmadmin", "a@example.com")
        assert admin["password_hash"].startswith("pbkdf2_sha256$")
        assert check_password(ADMIN_PASSWORD, admin["password_hash"])
        assert answers.read_bytes() == before
        log = settings_dir / "logs" / "unattended-setup.log"
        assert "may hold passwords or keys" in log.read_text(encoding="utf-8")
        written = _everything_written(settings_dir, data_root) + first.stdout.encode() + first.stderr.encode()
        assert ADMIN_PASSWORD.encode() not in written
        used = json.loads((settings_dir / "setup" / "answers_used").read_text(encoding="utf-8"))["used"]
        assert [entry["sha256"] for entry in used] == [hashlib.sha256(before).hexdigest()]

        again = run_answers(tmp_path, settings_dir, answers)
        assert again.code == 0 and again.result["skipped"].startswith("Setup is already finished")

        remove_key("setup", "completed_at", ini_path)  # what Reset setup does
        after_reset = run_answers(tmp_path, settings_dir, answers)
        assert after_reset.code == 0 and "already applied" in after_reset.result["skipped"]
        assert setup_finished(ini_path) is None

    def test_invalid_answers_exit_1_naming_the_ini_keys(self, tmp_path, settings_dir, secrets, data_root):
        """FR-UA-5: invalid answers exit 1 with the problems under the answers file's names; nothing is written."""
        answers = write_secret(secrets / "answers.ini", (
            f"[setup]\nmode = manager\n[paths]\ndata_dir = {data_root}\n"
            f"[server]\nhost = 127.0.0.1\nport = {free_port()}\n"
            "[admin]\nusername = farmadmin\npassword = password\n").encode())

        run = run_answers(tmp_path, settings_dir, answers)

        assert run.code == 1, run.stderr
        assert run.result["ok"] is False and run.result["mode"] == "manager"
        assert any(error.startswith("[admin] password: ") for error in run.result["errors"])
        assert not (settings_dir / "sethlans.ini").exists()
        assert not (settings_dir / "setup" / "answers_used").exists()


class TestWorkerModes:

    def test_worker_mode_maps_cards_and_secret_files_onto_setup_apply(self, tmp_path, settings_dir, secrets,
                                                                      data_root):
        """FR-UA-1, FR-UA-7, FR-SM-6: [worker] cards keys become the card addresses, the *_file secrets
        become --setup-apply's password and key, and only [setup] and [paths] are written."""
        fake = FakeWorkerCli(tmp_path / "fake-worker", [[0, ENROLLED]])
        ui_file = write_secret(secrets / "ui.txt", WORKER_PASSWORD.encode() + b"\r\n")
        key_file = write_secret(secrets / "key.txt", ENROLLMENT_KEY.encode())
        answers = write_secret(secrets / "answers.ini", (
            f"[setup]\nmode = worker\n[paths]\ndata_dir = {data_root}\n"
            f"[worker]\nmanager_url = https://farm-host:8443\nenrollment_key_file = {key_file}\n"
            f"ui_password_file = {ui_file}\ncompute = gpu\ncards = {CARD_B['key']}\n"
            "[manager]\nname = Render Farm\n").encode())

        run = run_answers(tmp_path, settings_dir, answers, fake_worker=fake.folder)

        assert run.code == 0, run.stderr
        assert run.result == {"ok": True, "mode": "worker", "errors": []}
        [applied] = fake.applied()
        assert applied["cards"] == [CARD_B["address"]] and applied["compute"] == "gpu"
        assert (applied["ui_password"], applied["enrollment_key"]) == (WORKER_PASSWORD, ENROLLMENT_KEY)
        assert (applied["manager_url"], applied["manager_name"]) == ("https://farm-host:8443", "Render Farm")
        parser = read_settings(settings_dir / "sethlans.ini")
        assert set(parser.sections()) == {"setup", "paths"}
        logged = _everything_written(settings_dir) + run.stdout.encode() + run.stderr.encode()
        for secret in (WORKER_PASSWORD, ENROLLMENT_KEY):
            assert secret.encode() not in logged

    def test_manager_worker_with_a_hash_from_hash_password_and_all_cards(self, tmp_path, settings_dir, data_root):
        """FR-UA-2, FR-UA-7: --hash-password's hash given by env replaces a password; cards = all ticks every
        card; everything comes from SETHLANS_SETUP_* env over a minimal file."""
        fake = FakeWorkerCli(tmp_path / "fake-worker", [[0, ENROLLED]])
        password_hash = hash_password(tmp_path, settings_dir, ADMIN_PASSWORD)
        folder = secret_folder(tmp_path)
        answers = write_secret(folder / "answers.ini", b"[setup]\nmode = manager\n")
        env = {
            "SETHLANS_SETUP_SETUP_MODE": "manager_worker",
            "SETHLANS_SETUP_PATHS_DATA_DIR": str(data_root),
            "SETHLANS_SETUP_SERVER_HOST": "127.0.0.1",
            "SETHLANS_SETUP_SERVER_PORT": str(free_port()),
            "SETHLANS_SETUP_ADMIN_USERNAME": "farmadmin",
            "SETHLANS_SETUP_ADMIN_PASSWORD_HASH": password_hash,
            "SETHLANS_SETUP_WORKER_COMPUTE": "gpu",
            "SETHLANS_SETUP_WORKER_CARDS": "all",
            "SETHLANS_SETUP_WORKER_COMBINE": "true",
            "SETHLANS_SETUP_WORKER_UI_PASSWORD": WORKER_PASSWORD,
        }

        run = run_answers(tmp_path, settings_dir, answers, extra_env=env, fake_worker=fake.folder)

        assert run.code == 0, run.stderr
        assert run.result["mode"] == "manager_worker"
        [applied] = fake.applied()
        assert applied["cards"] == [CARD_A["address"], CARD_B["address"]] and applied["combine"] is True
        assert read_settings(settings_dir / "sethlans.ini")["first_admin"]["password_hash"] == password_hash
