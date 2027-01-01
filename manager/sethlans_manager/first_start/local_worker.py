# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
FR-FS-3: trust for the local worker of a ``manager_worker`` machine.

Only when ``[setup] mode`` is ``manager_worker``. The local worker's
``config.json`` (its identity folder) is checked, and filesystem
trust runs again when:

* it has no ``manager.api_token``;
* its ``manager.manager_id`` is not this manager's (a new database);
* its token is no longer in the ``Token`` table.

Trust is today's pair: ``auto_enroll.auto_enroll_local_worker`` (a fresh
token for the local worker's account) and
``filesystem_trust.write_worker_config`` (merged into ``config.json``,
other keys kept). The worker's ``machine_id`` and name request are read
or created first under the shared config lock (``shared.worker_identity``,
WM-ID-1, WM-ENR-3) and given to ``auto_enroll``. It needs
``runtime_state.manager_id`` and the certificate fingerprint, which ``run_manager._prepare_runtime`` has set.
A failure of trust is exit 11. The token is never logged.

A worker that is trusted keeps its token. When only the manager's certificate
changed (#932), :func:`repin` writes the fingerprint this process has loaded
into its ``config.json``: same computer, same account, this manager's id, a
token this manager knows and a loopback address (or none). The worker reads it
when it starts. A failure there is only a warning: the manager starts, and the
next start tries again.
"""
import logging
from pathlib import Path
from typing import Optional

from sethlans_manager.error_text import short_error
from sethlans_manager.first_start.common import FirstStartError
from shared import worker_identity
from shared.config_lock import ConfigLockTimeoutError
from shared.manager_exit_codes import EXIT_FIRST_START_FAILED

logger = logging.getLogger(__name__)

TRUSTED_MODE = "manager_worker"
OWN_HOSTS = ("127.0.0.1", "localhost", "::1")


def _not_trusted(exc: Exception) -> FirstStartError:
    return FirstStartError(EXIT_FIRST_START_FAILED, f"the local worker could not be trusted: {short_error(exc)}")


def _manager_section(config_path: Path) -> dict:
    """The ``manager`` object of ``config.json`` read strictly under the config lock; empty when missing.

    A file that exists but cannot be read or parsed raises ``WorkerIdentityError``: it may hold the
    worker's token and machine id, so the start stops instead of replacing it (WM-ID-1).
    """
    with worker_identity.locked(config_path):
        loaded = worker_identity.read_strict(config_path)
    manager = loaded.get("manager")
    return manager if isinstance(manager, dict) else {}


def trust_reason(config_path: Path, manager_id: str) -> Optional[str]:
    """Why trust must run again, or ``None`` when the local worker is trusted.

    Raises ``WorkerIdentityError`` when ``config.json`` exists but cannot be read.
    """
    from rest_framework.authtoken.models import Token

    manager = _manager_section(config_path)
    token = manager.get("api_token")
    if not isinstance(token, str) or not token:
        return "it has no token"
    if str(manager.get("manager_id") or "") != manager_id:
        return "it is enrolled with another manager"
    if not Token.objects.filter(key=token).exists():
        return "its token no longer exists"
    return None


def repin(config_path: Path, manager_id: str, fingerprint: Optional[str]) -> bool:
    """Write ``fingerprint`` as the local worker's pin when it has another one of this manager; True when it did."""
    with worker_identity.locked(config_path):
        data = worker_identity.read_strict(config_path)
        manager = data.get("manager")  # read again under the lock: it may have been enrolled elsewhere meanwhile
        if not fingerprint or not isinstance(manager, dict) or str(manager.get("manager_id") or "") != manager_id:
            return False
        if manager.get("host") and manager["host"] not in OWN_HOSTS:
            return False  # it still points to another computer
        if manager.get("cert_fingerprint") == fingerprint:
            return False
        manager["cert_fingerprint"] = fingerprint
        worker_identity.write_atomic(config_path, data)
    return True


def _keep_trusted(config_path: Path, manager_id: str, fingerprint: Optional[str]) -> bool:
    """Give a trusted worker the manager's fingerprint when it changed; a failure never stops the start."""
    try:
        repinned = repin(config_path, manager_id, fingerprint)
    except (OSError, ConfigLockTimeoutError) as exc:  # the worker keeps its old pin; the next start tries again
        logger.warning("The local worker could not be given the manager's new certificate fingerprint; "
                       "it cannot connect until a later start succeeds: %s", short_error(exc))
        return False
    if repinned:
        logger.info("Gave the local worker the manager's new certificate fingerprint (%s); "
                    "a worker that is already running takes it when it restarts", config_path)
    else:
        logger.info("The local worker is trusted already (%s)", config_path)
    return repinned


def ensure_local_worker_trust(mode: Optional[str]) -> bool:
    """FR-FS-3. True when trust ran or the pin changed (the worker's ``config.json`` was written)."""
    if mode != TRUSTED_MODE:
        return False
    from sethlans_manager import runtime_state
    from workers.services import auto_enroll, filesystem_trust

    try:
        config_path = filesystem_trust.get_worker_config_path()  # creates the folder; may fail
    except Exception as exc:  # noqa: BLE001 - any failure stops the start with exit 11
        raise _not_trusted(exc) from None
    manager_id = str(runtime_state.manager_id)
    try:
        reason = trust_reason(config_path, manager_id)
    except (OSError, ConfigLockTimeoutError) as exc:  # an unreadable config.json or a busy lock stops the start
        raise _not_trusted(exc) from None
    if reason is None:
        return _keep_trusted(config_path, manager_id, runtime_state.cert_fingerprint)
    logger.info("Trusting the local worker again: %s", reason)
    try:
        machine_id = worker_identity.get_or_create_machine_id(config_path)
        name_request = worker_identity.read_name_request(config_path)
        envelope = auto_enroll.auto_enroll_local_worker(machine_id=machine_id, name_request=name_request)
        filesystem_trust.write_worker_config(
            config_path=config_path,
            api_token=envelope["api_token"],
            cert_fingerprint=envelope["cert_fingerprint"],
            manager_url=envelope["manager_url"],
            manager_id=envelope["manager_id"],
            worker_uuid=envelope.get("worker_uuid"),
            worker_name=envelope.get("name"),
        )
    except Exception as exc:  # noqa: BLE001 - any failure stops the start with exit 11
        raise _not_trusted(exc) from None
    logger.info("Wrote the local worker's enrollment to %s", config_path)
    return True
