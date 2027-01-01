# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The launcher loop from source, set up through its setup page, for the setup e2e tests.

:class:`SetupRun` is the launcher loop harness
(``tests/integration/launcher/_loop_harness.LoopRun``: the loop in this process with its real
children, free ports, the tray's markers) with the e2e environment:

* every per-user location is under the test's folder (``scratch_home.apply``) and the settings
  folder is ``SETHLANS_SETTINGS_DIR``; no ``SETHLANS_MANAGER_DATA_DIR`` or
  ``SETHLANS_WORKER_DATA_DIR`` is set, so the data folder named in the setup form decides where
  the database, media, logs and the worker's files go (FR-DF-3);
* one exception, from source only: a manager run from source keeps its TLS pair in
  ``<repo>/manager/tls`` (``tls_setup.get_tls_dir``). ``SETHLANS_TLS_DATA_DIR`` puts it where an
  installed manager keeps it, ``<settings>/manager/tls``, so nothing is written into the
  checkout and every client here verifies the manager's certificate;
* the worker claims at once (no idle detection) and heartbeats every 5 s.

The data folder (``data_root``) does not exist before the submit: setup creates it. On macOS
it is under the account's home, as ``tmp_path`` is under a system folder there.

A render run (``blender=True``) turns the manager's Blender cache runner on and uses the
session Blender cache (``tests.e2e.blender_cache``, which reads the manager's data folder and
database from the two keys of :meth:`SetupRun.cache_env`): :meth:`prepare_blender` right after
the submit is saved (setup has made the data folder; the manager has not started, it still has
to migrate a new database), :meth:`seed_blender` before the worker registers, and
:meth:`save_blender` after the loop has stopped.
"""
import json
import ssl
from pathlib import Path

import psutil
import pytest
import requests

from launcher import supervision
from tests._home_scratch import off_system_folder
from tests.e2e import blender_cache, scratch_home
from tests.e2e.helpers import admin_login
from tests.integration.launcher._loop_harness import START_S, LoopRun
from tests.integration.manager.setup_mode.caddy_front import caddy_binary_or_skip
from tests.integration.manager.setup_mode.setup_process import Client

ADMIN = "farmadmin"
ADMIN_PASSWORD = "E2e-Setup-Admin-4f8a2c71"
WORKER_PASSWORD = "E2e-Worker-Page-9d3b6e05"
TIMEOUT_S = 900
WORKER_ENV = {
    "SETHLANS_IDLE_DETECTION_ENABLED": "false",
    "SETHLANS_WORKER_HEARTBEAT_INTERVAL": "5",
    "SETHLANS_WORKER_POLLING_INTERVAL": "3",
    # #441: the scene cache keeps [scenes] MIN_FREE_GB free (default 20 GiB) and refuses every
    # scene below it; a runner's drive often has less. 1 is the lowest the setting takes.
    "SETHLANS_SCENES_MIN_FREE_GB": "1",
}
FETCH_SWITCH = "SETHLANS_DISABLE_RELEASE_FETCH"
# The earlier setup's files (AC-7, FR-DEL).
OLD_SETUP_FILES = ("topology.json", ".setup_complete", "pending_setup.json", ".wizard_done")
OLD_WIZARD_PORTS = range(8100, 8105)


class SetupRun(LoopRun):
    """One launcher loop on a fresh machine (see the module doc)."""

    def __init__(self, tmp_path: Path, monkeypatch, data_root: Path, blender: bool = False):
        self.data_root = data_root
        self.blender = blender
        super().__init__(tmp_path, monkeypatch)

    def _environment(self, monkeypatch) -> None:
        super()._environment(monkeypatch)
        env = scratch_home.apply({}, self.root, settings_dir=self.settings_dir)
        for name in scratch_home.INHERITED_PATH_VARS:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(self.settings_dir / "manager" / "tls"))
        for name, value in WORKER_ENV.items():
            monkeypatch.setenv(name, value)
        if self.blender:
            monkeypatch.delenv(FETCH_SWITCH, raising=False)

    def _seed_settings(self) -> None:
        self.settings_dir.rmdir()  # ``scratch_home.apply`` made it empty; the seed makes it again
        super()._seed_settings()

    # --- where things are ------------------------------------------------------------------

    def cert(self) -> Path:
        return self.settings_dir / "manager" / "tls" / "cert.pem"

    @property
    def base_url(self) -> str:
        return f"https://127.0.0.1:{self.public_port}"

    def manager_log_folder(self) -> Path:
        return self.data_root / "manager" / "logs"

    def worker_config(self) -> dict:
        return json.loads((self.settings_dir / "worker" / "config.json").read_text(encoding="utf-8"))

    def cache_env(self) -> dict:
        """The two keys ``blender_cache`` reads: the manager's data folder and its SQLite file."""
        manager = self.data_root / "manager"
        return {"SETHLANS_MANAGER_DATA_DIR": str(manager), "SETHLANS_DB_NAME": str(manager / "db.sqlite3")}

    # --- the setup page's calls, through the launcher's Caddy ------------------------------------

    def https_context(self) -> ssl.SSLContext:
        """Trusts only this machine's manager certificate; host names are checked."""
        return ssl.create_default_context(cafile=str(self.cert()))

    def setup_client(self) -> Client:
        """A setup session with the token, as the page gets one (verified TLS)."""
        client = Client(self.public_port, ssl_context=self.https_context())
        resp = client.auth(self.token_bytes().decode("ascii"))
        assert resp.status == 200, resp.raw
        return client

    def submit(self, answers: dict):
        return self.setup_client().submit(answers)

    def manager_answers(self, mode: str = "manager") -> dict:
        answers = {
            "mode": mode,
            "server": {"host": "127.0.0.1", "port": self.public_port},
            "data_folder": {"path": str(self.data_root)},
            "database": {"engine": "sqlite"},
            "admin": {"username": ADMIN, "email": "admin@example.com", "password": ADMIN_PASSWORD},
        }
        if mode == "manager_worker":
            answers["worker"] = worker_section()
        return answers

    # --- the running manager ----------------------------------------------------------------

    def session(self) -> requests.Session:
        """An admin session on the running manager (verified TLS)."""
        session = requests.Session()
        session.verify = str(self.cert())
        admin_login(session, self.base_url, ADMIN, ADMIN_PASSWORD)
        return session

    # --- the session Blender cache (render runs) ------------------------------------------------

    def prepare_blender(self) -> None:
        blender_cache.prepare(self.cache_env())

    def seed_blender(self) -> None:
        blender_cache.seed(self.cache_env(), timeout=START_S)

    def save_blender(self) -> None:
        blender_cache.save(self.cache_env())

    # --- what the loop runs -------------------------------------------------------------------

    def processes(self) -> list:
        """The loop's live children (manager, worker, setup mode, Caddy) and their descendants."""
        caddy = supervision.get_caddy_supervisor()
        handles = [self.ctx.manager, self.ctx.worker, self.ctx.setup_proc,
                   getattr(caddy, "_process", None) if caddy is not None else None]
        found = []
        for handle in handles:
            if handle is None or handle.poll() is not None:
                continue
            try:
                parent = psutil.Process(handle.pid)
                found.extend([parent, *parent.children(recursive=True)])
            except psutil.NoSuchProcess:
                continue
        return found


def worker_section(password: str = WORKER_PASSWORD) -> dict:
    return {"compute": "cpu", "cards": [], "combine": False, "unreal_enabled": False, "ui_password": password}


def answers_of(form: dict) -> dict:
    """The answer parts of ``GET /api/setup/form/``, as the page sends them unchanged
    (``answersOf`` in ``features/setup/setup-api.service.ts``)."""
    return {
        "mode": form["mode"],
        "server": dict(form["server"]),
        "data_folder": {"path": form["data_folder"]["path"]},
        "database": dict(form["database"]),
        "admin": dict(form["admin"]),
        "worker": dict(form["worker"], cards=list(form["worker"]["cards"])),
        "manager": dict(form["manager"], url=form["manager"]["url"].strip()),
    }


def files_holding(secret: str, *roots: Path) -> list:
    """Every file under ``roots`` whose bytes hold ``secret`` (UTF-8 or UTF-16-LE)."""
    needles = (secret.encode("utf-8"), secret.encode("utf-16-le"))
    found = []
    for path in _files(roots):
        data = path.read_bytes()
        if any(needle in data for needle in needles):
            found.append(path)
    return found


def old_setup_files(*roots: Path) -> list:
    return [path for path in _files(roots) if path.name in OLD_SETUP_FILES]


def _files(roots):
    seen = set()
    for root in roots:
        for path in Path(root).rglob("*"):
            if path not in seen and path.is_file() and not path.is_symlink():
                seen.add(path)
                yield path


def make_data_root(tmp_path: Path):
    """A data folder (not yet created) that setup's system-folder check accepts (module doc)."""
    for holder in off_system_folder(tmp_path):
        yield holder / "data"


@pytest.fixture
def data_root(tmp_path):
    yield from make_data_root(tmp_path)


@pytest.fixture
def setup_run(tmp_path, monkeypatch, data_root):
    """A :class:`SetupRun` (not started); stopped, with every child ended, at teardown."""
    caddy_binary_or_skip()
    run = SetupRun(tmp_path, monkeypatch, data_root)
    yield run
    run.stop()
