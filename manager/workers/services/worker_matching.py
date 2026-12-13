# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pieces enrollment and the local worker's ``auto_enroll`` share (WM-ID-3).

Matching is by machine id: candidate pks are selected first (the row with
this ``machine_id_hash``, and legacy rows without one that the caller
names), then locked ``FOR UPDATE`` in ascending pk through ``lock_own_rows``,
and the rules run on the locked rows.  Nothing here touches Job rows.
"""

import logging

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.authtoken.models import Token

from shared.worker_names import clean_worker_name

from ..constants_worker import WorkerApproval
from ..models import Worker
from .name_requests import apply_to_locked, raise_renamed_alert, seq_is_valid
from .row_locks import lock_own_rows
from .worker_users import get_or_create_worker_user

logger = logging.getLogger(__name__)


class MachineIdRace(Exception):
    """A unique race on ``machine_id_hash`` while adopting a legacy row (the caller re-matches)."""


def lock_candidates(machine_hash, legacy_q):
    """Return the locked candidate rows: the one with *machine_hash* plus those matching *legacy_q*.

    Must run inside ``transaction.atomic()``.  Candidates are found first
    and locked in ascending pk (WM-ID-3).
    """
    selector = Worker.objects.filter(Q(machine_id_hash=machine_hash) | legacy_q)
    pks = list(selector.order_by('pk').values_list('pk', flat=True))
    if not pks:
        return []
    return list(lock_own_rows(Worker.objects.filter(pk__in=pks).order_by('pk')))


def token_key_of(worker):
    """Return the key of the worker user's live token, or ``None`` (no user, or no token)."""
    if worker.user_id is None:
        return None
    # A fresh query after the candidate lock, never a join read before it.
    return Token.objects.filter(user_id=worker.user_id).values_list('key', flat=True).first()


def token_never_used(worker):
    """Return whether the row's current token has never been used: no heartbeat since it was issued.

    ``last_seen <= Token.created``, with ``Token.created`` read by a fresh query under the row lock.
    Enrollment sets ``last_seen`` before it creates the token, and every heartbeat moves it past.
    """
    if worker.user_id is None:
        return False
    created = Token.objects.filter(user_id=worker.user_id).values_list('created', flat=True).first()
    return created is not None and (worker.last_seen is None or worker.last_seen <= created)


def ensure_worker_user(user_model, worker):
    """Return the row's user; a row with none gets a new ``worker_<uuid hex>`` user, linked (WM-ID-3).

    Call under the row lock.  Raises ``RuntimeError`` when no user can be created.
    """
    if worker.user is not None:
        return worker.user
    user = get_or_create_worker_user(user_model, f"worker_{worker.uuid.hex}", worker.pk)
    if user is None:
        raise RuntimeError("Could not create worker user after retries.")
    Worker.objects.filter(pk=worker.pk).update(user=user)
    worker.user = user
    return user


def adopt_machine_id(worker, machine_hash, **fields):
    """Give the legacy row its machine id (and *fields*) with a conditional update; return whether it did.

    Raises:
        MachineIdRace: another row holds the hash (the savepoint is rolled back).
    """
    try:
        with transaction.atomic():
            changed = Worker.objects.filter(pk=worker.pk, machine_id_hash__isnull=True).update(
                machine_id_hash=machine_hash, **fields,
            )
    except IntegrityError:
        if Worker.objects.filter(machine_id_hash=machine_hash).exists():
            raise MachineIdRace() from None
        raise
    return changed == 1


def valid_name_request(name, seq):
    """Return ``(cleaned name, seq)`` for a usable request, else ``(None, None)`` (WM-NM-5, WM-NM-6)."""
    if not seq_is_valid(seq):
        return None, None
    cleaned = clean_worker_name(name)
    return (cleaned, seq) if cleaned is not None else (None, None)


def apply_enrollment_name(worker_pk, name, seq):
    """Apply an enrollment's name request to the locked row in a savepoint (WM-NM-6).

    ``name`` is ``""`` or ``None`` and ``seq`` ``None`` when the body carried
    no request.  An accepted worker's own rename raises ``worker_renamed``.
    """
    if not name or seq is None:
        return
    locked = Worker.objects.get(pk=worker_pk)
    _result, new_name = apply_to_locked(locked, seq, name)
    if new_name is not None and new_name != locked.name and locked.approval == WorkerApproval.ACCEPTED:
        raise_renamed_alert(locked, locked.name, new_name)


def touch_fields(hostname, ip_text):
    """Return the update fields every re-enrollment writes: hostname, source address, last_seen."""
    return {'hostname': hostname, 'enroll_ip': ip_text, 'last_seen': timezone.now()}
