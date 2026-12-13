# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Creating a worker row with its user (worker management WM-NM-4, WM-ENR-2).

Used by ``POST /api/enroll/`` and by the in-process ``auto_enroll``.  A new
row has its own uuid (made before the insert), a ``worker_<uuid hex>`` user
and a name made from its hostname, suffixed when taken.  The user creation
and the insert share one savepoint, so a failed insert leaves no user
behind; after an ``IntegrityError`` the cause is found by re-querying
(never from the error text): a taken ``name_key`` retries with the next
free suffix, at most 5 times, then the caller answers 409.  A taken
``machine_id_hash`` (two first enrollments of one machine) raises
``MachineIdTaken`` for the caller to resolve as a re-enrollment.
"""

import ipaddress
import logging
import uuid

from django.db import IntegrityError, transaction
from django.utils import timezone

from ..constants_worker import WorkerApproval
from ..models import Worker
from .worker_names import free_name, name_from_hostname, name_key
from .worker_users import get_or_create_worker_user

logger = logging.getLogger(__name__)

NAME_ATTEMPTS = 5
NO_FREE_NAME_DETAIL = "Choose another name for this worker."


class NoFreeName(Exception):
    """All suffixes are taken, or the name kept losing races (the caller answers 409)."""


class MachineIdTaken(Exception):
    """Another row holds this ``machine_id_hash`` (the savepoint is rolled back; the caller re-matches)."""


def parsed_ip(value):
    """Return ``str(ip_address(value))``, or ``None`` when it does not parse (WM-ST-1)."""
    try:
        address = ipaddress.ip_address(str(value).strip())
    except ValueError:
        return None
    if getattr(address, 'scope_id', None):  # an IPv6 zone ("fe80::1%eth0") is not a plain address
        return None
    return str(address)


def create_worker(
    user_model, hostname, ip, approval=WorkerApproval.PENDING, accepted_at=None,
    *, machine_id_hash=None, name=None, name_request_seq=0,
):
    """Insert a new worker with its user and a free name; return the ``Worker``.

    ``name`` is the requested name (already cleaned) the free name starts
    from, else the name made from the hostname (WM-NM-4); ``name_request_seq``
    is the request's seq, else 0 (WM-NM-6).

    Raises:
        NoFreeName: no free name within the attempts.
        MachineIdTaken: a row now holds *machine_id_hash*.
        RuntimeError: the worker user could not be created.
    """
    new_uuid = uuid.uuid4()
    base = name or name_from_hostname(hostname)
    address = parsed_ip(ip)
    for _attempt in range(NAME_ATTEMPTS):
        chosen = free_name(base, Worker.objects)
        if chosen is None:
            raise NoFreeName()
        try:
            with transaction.atomic():
                user = get_or_create_worker_user(user_model, f"worker_{new_uuid.hex}", None)
                if user is None:
                    raise RuntimeError("Could not create worker user after retries.")
                return Worker.objects.create(
                    uuid=new_uuid, hostname=hostname, name=chosen, user=user, approval=approval,
                    accepted_at=accepted_at, last_seen=timezone.now(), enroll_ip=address, first_ip=address,
                    machine_id_hash=machine_id_hash, name_request_seq=name_request_seq,
                )
        except IntegrityError:
            # The cause is found by re-querying, never from the error text (WM-NM-4).
            if machine_id_hash and Worker.objects.filter(machine_id_hash=machine_id_hash).exists():
                raise MachineIdTaken() from None
            if not Worker.objects.filter(name_key=name_key(chosen)).exists():
                raise
            logger.info("Worker name %r was taken meanwhile; trying the next free name.", chosen)
    raise NoFreeName()
