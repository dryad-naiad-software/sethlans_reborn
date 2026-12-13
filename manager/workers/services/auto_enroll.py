# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Internal ORM-based enrollment of the local worker.

Used at first start when ``[setup] mode`` is ``manager_worker``.
Bypasses the HTTP enrollment endpoint entirely — all database operations
happen inside a single atomic transaction.
"""

import logging
import socket

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from sethlans_manager import runtime_state
from sethlans_manager.bind_config import get_manager_bind
from shared.hostnames import clean_hostname
from workers.constants_worker import WorkerApproval
from workers.models import Worker
from workers.services.machine_ids import hash_machine_id
from workers.services.worker_matching import (
    MachineIdRace, adopt_machine_id, apply_enrollment_name, ensure_worker_user, lock_candidates, valid_name_request,
)
from workers.services.worker_rows import MachineIdTaken, create_worker
from workers.services.worker_tokens import issue_fresh_token

logger = logging.getLogger(__name__)

User = get_user_model()


def _match_or_create(hostname, machine_hash, name_request):
    """Return the locked-and-updated row for the local worker, creating it when none matches (WM-ENR-3).

    Matched by machine id; running in the manager's own process counts as
    token proof, so a matched row keeps its approval (never upgraded from
    pending, never refused).  A legacy row (no machine id) is matched only when
    it is this computer's own local row.  Only a new row is ``accepted``.
    """
    name, seq = None, None
    if name_request:
        name, seq = valid_name_request(name_request.get("name"), name_request.get("seq"))
    legacy = Q(machine_id_hash__isnull=True, hostname=hostname, set_up_with_manager=True)
    locked = lock_candidates(machine_hash, legacy)
    worker = next((w for w in locked if w.machine_id_hash == machine_hash), None)
    if worker is None:
        worker = next(
            (w for w in locked
             if w.machine_id_hash is None and adopt_machine_id(w, machine_hash, hostname=hostname)),
            None,
        )
    if worker is None:
        # The local worker is accepted at once: choosing "manager and
        # worker" counts as the admin's accept (WM-ENR-3).
        return create_worker(
            User, hostname, None, approval=WorkerApproval.ACCEPTED, accepted_at=timezone.now(),
            machine_id_hash=machine_hash, name=name, name_request_seq=seq or 0,
        )
    apply_enrollment_name(worker.pk, name, seq)
    return worker


def _enroll_once(hostname, machine_hash, name_request):
    """One transaction: match or create, mark the row local, issue the fresh token; return ``(row, token)``."""
    with transaction.atomic():
        worker = _match_or_create(hostname, machine_hash, name_request)
        # The row this process set up for its own co-located worker (the Workers page tells it apart).
        Worker.objects.filter(pk=worker.pk).update(hostname=hostname, set_up_with_manager=True)
        token = issue_fresh_token(ensure_worker_user(User, worker))
        return Worker.objects.get(pk=worker.pk), token


def auto_enroll_local_worker(
    hostname: str | None = None, *, machine_id: str, name_request: dict | None = None,
) -> dict:
    """Enroll the co-located worker without an HTTP round-trip.

    Matches (or creates) the ``Worker`` row by *machine_id*, with its
    ``worker_<uuid hex>`` user (flagged
    ``set_up_with_manager``), issues a
    fresh DRF token (any previous key of the user is deleted in the
    same transaction, issue #221), then returns the envelope the worker
    agent needs to configure itself.

    Its caller, the manager's first-start step
    (``sethlans_manager.first_start.local_worker``), writes this
    envelope's token into the local worker's ``config.json``. It calls
    this only when that worker has no token, one for another manager,
    or one no longer in the ``Token`` table, so it cannot strand a
    worker running with a working token.

    Parameters
    ----------
    machine_id:
        The local worker's machine id (canonical UUID text); only its hash is stored.
    name_request:
        The worker's pending name request ``{"seq": int, "name": str}`` or
        *None*: it names a new row, or is applied to an existing one (WM-NM-6).
    hostname:
        Defaults to ``socket.gethostname()`` when *None*, cleaned with
        ``shared.hostnames.clean_hostname`` so the worker's own heartbeat
        hostname passes the manager's check.

    Returns
    -------
    dict
        Keys: ``api_token``, ``cert_fingerprint``, ``manager_id``,
        ``manager_url``, ``hostname``, ``worker_uuid``, ``name``.

    Raises
    ------
    RuntimeError
        If ``runtime_state.manager_id`` or
        ``runtime_state.cert_fingerprint`` is *None* (server not fully
        initialised).
    """
    if runtime_state.manager_id is None:
        raise RuntimeError(
            "Cannot auto-enroll: runtime_state.manager_id is None "
            "(server not fully initialised)."
        )
    if runtime_state.cert_fingerprint is None:
        raise RuntimeError(
            "Cannot auto-enroll: runtime_state.cert_fingerprint is "
            "None (TLS certificate not loaded)."
        )

    if hostname is None:
        hostname = clean_hostname(socket.gethostname())

    machine_hash = hash_machine_id(machine_id)
    try:
        worker, token = _enroll_once(hostname, machine_hash, name_request)
    except (MachineIdTaken, MachineIdRace):
        # Another start made the row meanwhile: match again once, in a new transaction.
        worker, token = _enroll_once(hostname, machine_hash, name_request)

    # Build the manager URL using loopback — this is a local worker.
    # Same env > settings file > default order as the manager's own
    # start (issue #313).
    _host, port = get_manager_bind()
    manager_url = f"https://127.0.0.1:{port}"

    logger.info(
        "Auto-enrolled local worker '%s' (token=%s...)",
        hostname,
        token.key[:8],
    )

    return {
        "api_token": token.key,
        "cert_fingerprint": runtime_state.cert_fingerprint,
        "manager_id": runtime_state.manager_id,
        "manager_url": manager_url,
        "hostname": hostname,
        "worker_uuid": str(worker.uuid),
        "name": worker.name,
    }
