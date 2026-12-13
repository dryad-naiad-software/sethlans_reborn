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
from django.utils import timezone

from sethlans_manager import runtime_state
from sethlans_manager.bind_config import get_manager_bind
from shared.hostnames import clean_hostname
from workers.constants_worker import WorkerApproval
from workers.models import Worker
from workers.services.row_locks import lock_own_rows
from workers.services.worker_rows import create_worker
from workers.services.worker_tokens import issue_fresh_token
from workers.views._helpers import get_or_create_worker_user

logger = logging.getLogger(__name__)

User = get_user_model()


def auto_enroll_local_worker(hostname: str | None = None) -> dict:
    """Enroll the co-located worker without an HTTP round-trip.

    Creates (or reuses) the Django user and ``Worker`` row (flagged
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
    hostname:
        Defaults to ``socket.gethostname()`` when *None*, cleaned with
        ``shared.hostnames.clean_hostname`` so the worker's own heartbeat
        hostname passes the manager's check.

    Returns
    -------
    dict
        Keys: ``api_token``, ``cert_fingerprint``, ``manager_id``,
        ``manager_url``, ``hostname``.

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

    with transaction.atomic():
        worker = lock_own_rows(Worker.objects).filter(
            hostname=hostname,
        ).order_by('pk').first()
        if worker is None:
            # The local worker is accepted at once: choosing "manager and
            # worker" counts as the admin's accept (WM-ENR-3).
            worker = create_worker(
                User, hostname, None, approval=WorkerApproval.ACCEPTED, accepted_at=timezone.now(),
            )
        elif worker.user is None:
            worker.user = get_or_create_worker_user(User, f"worker_{worker.uuid.hex}", worker.pk)
            if worker.user is None:
                raise RuntimeError(
                    f"Failed to create worker user for '{hostname}'."
                )
            Worker.objects.filter(pk=worker.pk).update(user=worker.user)
        # The row this process set up for its own co-located worker (the Workers page tells it apart).
        Worker.objects.filter(pk=worker.pk).update(set_up_with_manager=True)
        user = worker.user

        token = issue_fresh_token(user)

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
    }
