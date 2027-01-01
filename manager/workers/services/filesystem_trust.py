# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Filesystem-trust bridge: manager writes the local worker config directly.

When ``[setup] mode`` is ``manager_worker``, the manager must
bootstrap the co-located worker by writing its ``config.json`` with
enrollment data (API token, certificate fingerprint, manager URL and ID).

**FR-FT1** — Nothing from ``worker/`` is imported; the write is
``shared.worker_identity.write_atomic`` (the same code the worker's
identity accessor uses).

**FR-FT3** — Durable write: ``json.dump`` to a temp file in the same
folder, ``os.fsync()`` it, then ``os.replace()`` (retried on Windows while
a reader holds the file), owner-only from birth of the temp file; all under the worker's
cross-process config lock.
"""

import logging
import urllib.parse
from pathlib import Path

from shared import worker_identity
from shared.frozen_paths import get_identity_dir
from shared.restrict_folder import ensure_restricted_dir

logger = logging.getLogger(__name__)

CONFIG_FILENAME = "config.json"


def get_worker_config_path() -> Path:
    """Return the path to the worker's ``config.json``.

    The worker's identity folder, resolved by the same shared function
    the worker agent uses (:func:`shared.frozen_paths.get_identity_dir`).
    Creates the directory tree if it does not exist.

    Env override: ``SETHLANS_WORKER_DATA_DIR`` (must be absolute).
    Default: ``<settings folder>/worker`` (``%LOCALAPPDATA%/Sethlans/worker/``,
    ``~/Library/Application Support/Sethlans/worker/``,
    ``$XDG_DATA_HOME/sethlans/worker/`` or
    ``~/.local/share/sethlans/worker/``).
    """
    data_dir = _resolve_data_dir()
    ensure_restricted_dir(data_dir)  # owner-only when created here (WM-ID-1)
    return data_dir / CONFIG_FILENAME


def write_worker_config(
    config_path: Path,
    api_token: str,
    cert_fingerprint: str,
    manager_url: str,
    manager_id: str,
    worker_uuid: str | None = None,
    worker_name: str | None = None,
) -> None:
    """Persist enrollment data into the worker's ``config.json``.

    Parses *manager_url* to extract host and port, builds the
    canonical JSON structure, and writes it using the FR-FT3 durable
    write protocol, under the worker's own cross-process config lock
    (``shared.config_lock``, WM-ID-1).

    If *config_path* already exists, its contents are read strictly and the
    ``manager`` key is replaced; every other key is kept, among them the
    top-level ``machine_id``, ``worker_uuid``, ``worker_name``,
    ``name_request`` and ``name_request_last_seq`` (WM-NM-5). A missing
    ``machine_id`` is created. *worker_uuid* and *worker_name* (the answer's)
    replace the stored ones when given. A file that exists but cannot be read
    or parsed raises ``worker_identity.WorkerIdentityError`` and nothing is
    written.
    """
    parsed = urllib.parse.urlparse(manager_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 8080

    new_manager = {
        "api_token": api_token,
        "cert_fingerprint": cert_fingerprint,
        "manager_id": manager_id,
        "host": host,
        "port": port,
    }
    with worker_identity.locked(config_path):
        merged = worker_identity.read_strict(config_path)
        worker_identity.ensure_machine_id(merged)
        merged["manager"] = new_manager
        if worker_uuid is not None:
            merged["worker_uuid"] = worker_uuid
        if worker_name is not None:
            merged["worker_name"] = worker_name
        worker_identity.write_atomic(config_path, merged)

    logger.info(
        "Worker config written to %s (manager_id=%s)",
        config_path, manager_id,
    )


# ---- Internal helpers ------------------------------------------------


def _resolve_data_dir() -> Path:
    """Return the worker's identity folder, where ``config.json`` lives.

    :func:`shared.frozen_paths.get_identity_dir` (shared code, not a
    worker import, so FR-FT1 holds): ``SETHLANS_WORKER_DATA_DIR`` when
    set, else ``<settings folder>/worker``. It never moves with the
    data folder.
    """
    return get_identity_dir("worker")
