# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Matching and writing for ``POST /api/enroll/`` (worker management WM-ID-3, WM-ENR-4, WM-ENR-5).

Matching is by machine id only, on rows locked in ascending pk
(``worker_matching``).  The rules, in order:

1. A row with this ``machine_id_hash``.  With a valid token proof the
   approval stays and the new token is also wrapped under the old one; with
   none, a row whose user still has a token is refused (409, nothing
   changes), and a row without a live token goes back to ``pending``.
   Exception: a ``pending`` row whose current token has never been used
   (``last_seen <= Token.created``: no heartbeat since it was issued) gets a
   fresh token instead, the answer to its first enrollment may have been
   lost.  It stays pending and keeps its name and open alert.
2. A legacy row (no ``machine_id_hash``) with this hostname whose user's
   token the proof matches: it adopts the machine id and keeps its approval.
3. Otherwise a new ``pending`` row, after the flood limits.

A second computer with an existing worker's hostname or name lands in rule 3
and never touches the other row.  Pure database work: the view does the
request checks, the nonce and the answer.
"""

import hmac
import logging
from dataclasses import dataclass
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from ..constants_worker import WorkerApproval
from ..enrollment_key import compute_token_proof, load_current
from ..models import Worker
from .enroll_alerts import raise_waiting_for_approval
from .worker_matching import (
    MachineIdRace, adopt_machine_id, apply_enrollment_name, ensure_worker_user, lock_candidates, touch_fields,
    token_key_of, token_never_used, valid_name_request,
)
from .worker_rows import MachineIdTaken, create_worker, parsed_ip
from .worker_tokens import issue_fresh_token

logger = logging.getLogger(__name__)

ALREADY_ENROLLED_DETAIL = (
    'This worker is already enrolled. To enroll it again, use "Make it join again" or "Remove" in the "..." menu '
    'of the machine on the Machines page.'
)
TOO_MANY_PENDING_DETAIL = "Too many workers are waiting for approval."
TOO_MANY_NEW_DETAIL = "Too many new workers from this address. Try again later."
MAX_PENDING = 20
MAX_NEW_PER_ADDRESS = 10
NEW_ROW_WINDOW = timedelta(hours=1)


class EnrollRefused(Exception):
    """The enrollment is refused with *status* and *detail*; nothing was written."""

    def __init__(self, status, detail):
        super().__init__(detail)
        self.status = status
        self.detail = detail


@dataclass(frozen=True)
class EnrollRequest:
    """The checked request: ``message`` is the proof v2 text the token proof covers."""

    hostname: str
    machine_hash: str
    name: str
    name_seq: int | None
    token_proof: str | None
    message: bytes
    ip: str
    key: str  # the canonical key the proof was checked against (WM-KEY-1)


@dataclass(frozen=True)
class EnrollResult:
    """The row, its fresh token, and the old token key when the answer must be wrapped under it."""

    worker: Worker
    token: object
    wrap_under: str | None


def _proof_ok(request, token_key):
    """Return whether the request's token proof matches *token_key* (constant time)."""
    if request.token_proof is None or token_key is None:
        return False
    return hmac.compare_digest(compute_token_proof(token_key, request.message), request.token_proof)


def _finish(user_model, worker, wrap_under=None):
    """Issue the fresh token for the (locked) row and return the result with the row re-read."""
    user = ensure_worker_user(user_model, worker)
    token = issue_fresh_token(user)
    return EnrollResult(Worker.objects.get(pk=worker.pk), token, wrap_under)


def _reenroll_by_machine(user_model, request, row):
    """Rule 1: the row with this machine id."""
    token_key = token_key_of(row)
    fields = touch_fields(request.hostname, parsed_ip(request.ip))
    if _proof_ok(request, token_key):
        Worker.objects.filter(pk=row.pk).update(**fields)
        apply_enrollment_name(row.pk, request.name, request.name_seq)
        return _finish(user_model, row, wrap_under=token_key)
    if token_key is not None and not (row.approval == WorkerApproval.PENDING and token_never_used(row)):
        raise EnrollRefused(409, ALREADY_ENROLLED_DETAIL)
    if token_key is not None:
        # Pending and its token never used: the answer to its first enrollment was lost.
        # Fresh token, still pending, name kept, no name request, the open alert stays.
        Worker.objects.filter(pk=row.pk).update(**fields)
        return _finish(user_model, row)
    # No live token (made to join again, key revoked, or a deleted user): back to pending; name and disabled_* are kept.
    Worker.objects.filter(pk=row.pk).update(
        approval=WorkerApproval.PENDING, accepted_at=None, accepted_by=None, **fields,
    )
    result = _finish(user_model, row)
    raise_waiting_for_approval(result.worker)
    return result


def _adopt_legacy(user_model, request, locked):
    """Rule 2: the legacy row whose token the proof matches, else ``None``."""
    for row in locked:
        if row.machine_id_hash is not None or row.hostname != request.hostname:
            continue
        token_key = token_key_of(row)
        if not _proof_ok(request, token_key):
            continue
        fields = touch_fields(request.hostname, parsed_ip(request.ip))
        if not adopt_machine_id(row, request.machine_hash, **fields):
            continue
        apply_enrollment_name(row.pk, request.name, request.name_seq)
        return _finish(user_model, row, wrap_under=token_key)
    return None


def _check_flood_limits(ip_text, now):
    """Raise ``EnrollRefused`` (429) past the pending cap or the per-address new-row limit (WM-ENR-4)."""
    if Worker.objects.filter(approval=WorkerApproval.PENDING).count() >= MAX_PENDING:
        raise EnrollRefused(429, TOO_MANY_PENDING_DETAIL)
    recent = Worker.objects.filter(first_seen__gte=now - NEW_ROW_WINDOW)
    # The whole address, not the IPv6 /64: a LAN shares one, so a farm of over 10 machines could not
    # enroll within an hour. A new row needs the 80-bit key and MAX_PENDING caps them farm-wide.
    recent = recent.filter(first_ip=ip_text) if ip_text else recent.filter(first_ip__isnull=True)
    if recent.count() >= MAX_NEW_PER_ADDRESS:
        raise EnrollRefused(429, TOO_MANY_NEW_DETAIL)


def _create_pending(user_model, request):
    """Rule 3: a new pending row with its own uuid, user and name, and its alert."""
    ip_text = parsed_ip(request.ip)
    _check_flood_limits(ip_text, timezone.now())
    name, seq = valid_name_request(request.name, request.name_seq)
    worker = create_worker(
        user_model, request.hostname, request.ip, machine_id_hash=request.machine_hash,
        name=name, name_request_seq=seq or 0,
    )
    raise_waiting_for_approval(worker)
    return EnrollResult(worker, issue_fresh_token(worker.user), None)


def _match_and_write(user_model, request):
    locked = lock_candidates(request.machine_hash, Q(machine_id_hash__isnull=True, hostname=request.hostname))
    row = next((w for w in locked if w.machine_id_hash == request.machine_hash), None)
    if row is not None:
        return _reenroll_by_machine(user_model, request, row)
    try:
        adopted = _adopt_legacy(user_model, request, locked)
    except MachineIdRace:
        raise MachineIdTaken() from None
    return adopted or _create_pending(user_model, request)


def enroll_worker(user_model, request):
    """Match or create the row for *request* and return an :class:`EnrollResult`.

    A unique race on ``machine_id_hash`` (two first enrollments of one
    machine) is resolved once as rule 1 in a new transaction (its plain
    select sees what the other one committed), then 409.

    Raises:
        EnrollRefused: 409 for an enrolled row without token proof, 429 for the flood limits.
        NoFreeName: no free name for a new row (the caller answers 409).
    """
    for _attempt in (0, 1):
        try:
            with transaction.atomic():
                result = _match_and_write(user_model, request)
                # Last: a key rotated since the proof check rolls the whole write back.
                if load_current() != request.key:
                    raise EnrollRefused(403, "Invalid enrollment key.")
                return result
        except MachineIdTaken:
            logger.info("A machine id was enrolled concurrently; matching again.")
    raise EnrollRefused(409, ALREADY_ENROLLED_DETAIL)
