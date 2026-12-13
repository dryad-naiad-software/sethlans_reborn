# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One strict read of the worker's identity keys (worker management WM-ID-1, WM-NM-5).

``snapshot()`` is what enrollment uses: the machine id (made once when
missing, through the one accessor in ``shared.worker_identity``), the pending
name request, the stored worker uuid and name, and the saved token, all from
one read of ``config.json`` under the shared config lock, so the body, the
proof lines and the answer checks agree. The token is read from
``config.json`` only, never from a legacy ``config.ini``. Nothing here logs
the machine id or the token.
"""
from typing import NamedTuple, Optional

from shared import worker_identity
from shared.worker_identity import WorkerIdentityError  # noqa: F401 - callers catch it from here
from sethlans_worker_agent import config_store


class Snapshot(NamedTuple):
    machine_id: str
    request: Optional[dict]  # {"seq": int, "name": str} or None
    worker_uuid: Optional[str]
    worker_name: Optional[str]
    token: Optional[str]


def config_path():
    """The worker's ``config.json``."""
    return config_store.user_config_path()


def machine_id() -> str:
    """The install's machine id, made and stored once (WM-ID-1); every worker caller uses this."""
    return worker_identity.get_or_create_machine_id(config_path())


def _text(value) -> Optional[str]:
    return value if isinstance(value, str) and value else None


def snapshot() -> Snapshot:
    """One locked strict read, creating the machine id when missing. Raises :class:`WorkerIdentityError`."""
    data = worker_identity.update_locked(config_path(), worker_identity.ensure_machine_id)
    manager = data.get("manager")
    stored_uuid = data.get("worker_uuid")
    return Snapshot(
        machine_id=data["machine_id"],
        request=worker_identity.request_from(data),
        worker_uuid=stored_uuid if worker_identity.is_canonical_uuid(stored_uuid) else None,
        worker_name=_text(data.get("worker_name")),
        token=_text(manager.get("api_token")) if isinstance(manager, dict) else None,
    )


def stored_worker_uuid() -> Optional[str]:
    """The saved ``worker_uuid`` (shape checked), or ``None``; never raises."""
    try:
        stored = config_store.get("worker_uuid")
    except (OSError, ValueError):
        return None
    return stored if worker_identity.is_canonical_uuid(stored) else None
