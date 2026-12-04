# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Environment configuration for E2E test subprocesses.

Provides env-dict builders for the Django manager and worker agent,
along with shared constants (paths, credentials, secrets).

Enrollment changes (worker-enrollment spec, FR-15/FR-24/FR-28/FR-32):

- ``generate_secrets()`` returns a valid Crockford base32 enrollment
  key by calling ``workers.enrollment_key.generate_key()``. The old
  implementation used ``secrets.token_urlsafe(32)`` which produces a
  43-character base64 string that is rejected by the manager's new
  ``normalize()`` format validation.

- ``build_worker_env()`` uses ``SETHLANS_WORKER_ENROLLMENT_KEY``
  (the worker enrolls with it at start, setup-rebuild FR-WK-6), NOT the old
  ``SETHLANS_MANAGER_ENROLLMENT_KEY``. The "empty string to wipe stale
  state" pattern for ``api_token`` / ``cert_fingerprint`` has been
  removed because FR-28 now ignores those env vars entirely (they are
  the "post-enrollment credential triple" and are managed exclusively
  by the JSON config store).

- Per-user folders (#387): both builders always point every per-user
  location (the Sethlans settings folder, ``HOME``/``USERPROFILE``,
  ``LOCALAPPDATA``/``APPDATA``, the ``XDG_*_HOME`` folders) under the
  test's scratch root through ``tests.e2e.scratch_home.apply``. There is
  no opt-out: a subprocess never reads or writes the real per-user
  Sethlans folder, and no state leaks from one test into the next.
"""

import os
import secrets as _py_secrets
import socket
from pathlib import Path

# ``workers`` is the manager-side Django app; ``pytest.ini`` puts
# ``manager/`` on the pythonpath, so ``workers.enrollment_key`` is
# importable from test code without any sys.path gymnastics.
from workers.enrollment_key import generate_key as _generate_crockford_key

from tests.e2e import scratch_home


REPO_ROOT = Path(__file__).resolve().parent.parent.parent
MANAGE_PY = str(REPO_ROOT / "manager" / "manage.py")
RUN_MANAGER = str(REPO_ROOT / "manager" / "run_manager.py")
WORKER_ENTRY = str(REPO_ROOT / "worker" / "run_worker.py")

# Credentials for the test admin user.
ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "testpass123!"
ADMIN_EMAIL = "admin@test.local"


def find_free_port():
    """Find and return a free TCP port using OS allocation."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def build_manager_env(
    db_path, media_root, enrollment_key, secret_key, port,
):
    """
    Build the environment dict for the manager subprocess.

    All secrets are passed exclusively via env vars -- never
    written to os.environ in the parent process.

    ``enrollment_key`` MUST be a Crockford base32 16-char key (or its
    hyphenated display form). ``normalize()`` accepts both; anything
    else will be rejected at manager startup with a non-zero exit.

    Post-Waitress-migration (Caddy+Waitress topology): ``port`` here is
    repurposed as the **public TLS port** that Caddy binds. Waitress
    itself listens plaintext on two additional loopback ports (public
    vhost + internal vhost); ``start_manager`` in ``process_manager.py``
    allocates those ports and injects the corresponding
    ``SETHLANS_MANAGER_WAITRESS_PORT_PUBLIC`` /
    ``SETHLANS_MANAGER_WAITRESS_PORT_INTERNAL`` env vars on top of this
    dict before spawning the manager. ``SETHLANS_MANAGER_PORT`` is left
    pointing at the Caddy port for the banner label only; Waitress
    never reads it.

    The scratch root is the folder holding ``db_path`` (each harness's
    temp dir). Under it: ``manager_data/`` is the manager's data folder
    (``SETHLANS_MANAGER_DATA_DIR``: logs, the Blender cache, the bundled
    FFmpeg) and settings folder (so ``sethlans.ini`` stays there), with
    ``manager_data/tls/`` holding ``cert.pem`` + ``key.pem`` inside it as
    the Caddyfile template requires; every other per-user location is
    under ``home/`` (``scratch_home``, #387).
    """
    root = Path(db_path).resolve().parent
    manager_data = root / "manager_data"
    # First, so the paths set below are not dropped as inherited ones.
    env = scratch_home.apply(os.environ.copy(), root, settings_dir=manager_data)
    # Ensure the project root, manager/, and worker/ are on PYTHONPATH
    # so the subprocess can import shared.frozen_paths (project root),
    # sethlans_manager (manager/), and sethlans_worker_agent (worker/).
    pp = os.pathsep.join([
        str(REPO_ROOT),
        str(REPO_ROOT / "manager"),
        str(REPO_ROOT / "worker"),
    ])
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{pp}{os.pathsep}{existing}" if existing else pp
    env.update({
        "DJANGO_SETTINGS_MODULE": "sethlans_manager.settings",
        "SETHLANS_DB_NAME": str(db_path),
        "SETHLANS_MEDIA_ROOT": str(media_root),
        "SETHLANS_SECURITY_SECRET_KEY": secret_key,
        "SETHLANS_SECURITY_DEBUG": "true",
        "SETHLANS_SECURITY_ENROLLMENT_KEY": enrollment_key,
        "SETHLANS_MANAGER_HOST": "127.0.0.1",
        "SETHLANS_MANAGER_PORT": str(port),
        "DJANGO_SUPERUSER_USERNAME": ADMIN_USERNAME,
        "DJANGO_SUPERUSER_PASSWORD": ADMIN_PASSWORD,
        "DJANGO_SUPERUSER_EMAIL": ADMIN_EMAIL,
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    tls_data_dir = manager_data / "tls"
    tls_data_dir.mkdir(parents=True, exist_ok=True)
    env["SETHLANS_TLS_DATA_DIR"] = str(tls_data_dir)
    env["SETHLANS_MANAGER_DATA_DIR"] = str(manager_data)
    return env


# Every secret the manager, the worker, the launcher or the tray reads from
# the environment (names searched in manager/, shared/, launcher/, worker/).
SECRET_VARS = (
    "SETHLANS_SECURITY_SECRET_KEY", "SETHLANS_SECURITY_ENROLLMENT_KEY", "SETHLANS_WORKER_ENROLLMENT_KEY",
    "DJANGO_SUPERUSER_PASSWORD", "SETHLANS_ADMIN_PASSWORD", "SETHLANS_ADMIN_PASSWORD_FILE",
    "SETHLANS_DB_PASSWORD", "SETHLANS_DB_PASSWORD_FILE",
    "SETHLANS_WORKER_UI_PASSWORD", "SETHLANS_WORKER_UI_PASSWORD_FILE", "SETHLANS_TRAY_IPC_SECRET",
)


def build_caddy_env(manager_env):
    """The environment for the manager's Caddy: the scratch per-user folders of ``manager_env`` and no secrets.

    Caddy keeps its own data and config under the per-user folders
    (#387); it needs none of the manager's settings. It starts from the
    test process's environment, so every secret there (a CI container may
    set ``SETHLANS_SECURITY_SECRET_KEY``) is dropped as well.
    """
    manager_data = Path(manager_env["SETHLANS_MANAGER_DATA_DIR"])
    env = {name: value for name, value in os.environ.items() if name.upper() not in SECRET_VARS}
    return scratch_home.apply(env, manager_data.parent, settings_dir=manager_data)


def build_worker_env(
    enrollment_key, manager_host, manager_port, worker_data_dir,
):
    """
    Build the environment dict for the worker subprocess.

    Uses the SETHLANS_{SECTION}_{KEY} naming convention from
    worker config.py. Enrollment at start (setup-rebuild FR-WK-6) reads
    ``SETHLANS_WORKER_ENROLLMENT_KEY``, NOT the old
    ``SETHLANS_MANAGER_ENROLLMENT_KEY`` — the manager-namespaced name
    no longer exists in the codebase.

    ``worker_data_dir`` (required) is the worker's scratch root: its
    settings folder is ``<worker_data_dir>/settings`` (identity and data
    in ``settings/worker/``, see ``scratch_home.worker_identity_dir``) and
    every other per-user location is under ``<worker_data_dir>/home``
    (#387).
    """
    env = scratch_home.apply(os.environ.copy(), worker_data_dir)
    env.update({
        "SETHLANS_MANAGER_HOST": manager_host,
        "SETHLANS_MANAGER_PORT": str(manager_port),
        # FR-WK-6: enrollment at start. The manager-prefixed
        # variant from the legacy heartbeat-enrollment flow is gone.
        "SETHLANS_WORKER_ENROLLMENT_KEY": enrollment_key,
        "SETHLANS_WORKER_HEARTBEAT_INTERVAL": "5",
        "SETHLANS_WORKER_POLLING_INTERVAL": "3",
        "SETHLANS_WORKER_UI_ENABLED": "false",
        # Disable idle detection so the worker claims jobs immediately
        # regardless of host keyboard/mouse activity (e.g., active CI
        # runners on artist workstations like macOS Apple Silicon).
        "SETHLANS_IDLE_DETECTION_ENABLED": "false",
        # #441: the scene cache keeps [scenes] MIN_FREE_GB free (default 20 GiB) and refuses every
        # scene below it; a runner's drive often has less. 1 is the lowest the setting takes.
        "SETHLANS_SCENES_MIN_FREE_GB": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    })
    # FR-28 exception list: SETHLANS_MANAGER_API_TOKEN,
    # SETHLANS_MANAGER_CERT_FINGERPRINT, and SETHLANS_MANAGER_MANAGER_ID
    # are IGNORED by config.py (logged + dropped). Setting them to ""
    # as the old code did accomplishes nothing — the JSON config store
    # that enrollment fills is authoritative. Instead of setting them, we
    # isolate the JSON config store via the per-test data dir (above).
    return env


def generate_secrets():
    """Generate per-test-class secrets for enrollment and Django.

    The enrollment key is a 16-character Crockford base32 string (see
    ``workers.enrollment_key.generate_key``), which is the only format
    the manager's ``normalize()`` accepts per FR-15.
    """
    return {
        "enrollment_key": _generate_crockford_key(),
        "secret_key": _py_secrets.token_urlsafe(50),
    }
