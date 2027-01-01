# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The admin's worker actions (worker management WM-ADM-2..4, WM-NM-7, WM-ST-4).

Every write is a ``QuerySet.update()`` of the new columns, never a ``save()``
and never ``last_seen``, so an admin action cannot make a worker look alive.
Each function takes the worker's pk (the view resolved the uuid once) and
returns the refreshed row, ``None`` when it is gone.

Disable (WM-ADM-3): a conditional update committed on its own, then the
cutoff, then each RENDERING job of the worker goes back to the queue,
uncounted, in its own Job-first transaction.  Remove (WM-ADM-4): those
steps, then one transaction that locks the worker's Job rows (ascending pk),
locks the Worker (a worker enabled again meanwhile aborts with 409), requeues any still RENDERING, decides whether its user is
a plain worker user *before* the delete, deletes the worker and then the
user (only its tokens when it is not a plain worker user).
"""

import hmac
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import DatabaseError, IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.authtoken.models import Token

from sethlans_manager import runtime_state

from ..constants import WORKER_STALENESS_SECONDS
from ..constants_worker import TAKEN_BACK_DISABLED, TAKEN_BACK_REMOVED, NotificationKind, WorkerApproval
from ..models import Job, JobStatus, Notification, Worker
from ..parent_status import take_write_lock
from .worker_users import _is_reusable_worker_user
from ..views.stuck_jobs import requeue_uncounted
from ..worker_states import eligible_q
from . import worker_reconcile
from .account_locks import lock_acting
from .blender_cache import runner as blender_cache_runner
from .machine_test_disable import cancel_pilots_of
from .row_locks import lock_own_rows
from .verify_code import verify_code_for
from .worker_names import NAME_RULE_MESSAGE, clean_worker_name, name_key

logger = logging.getLogger(__name__)

NAME_TAKEN_DETAIL = "Another machine already uses this name."
ENABLED_AGAIN_DETAIL = "This machine was turned on for Sethlans again; try Remove again."
CODE_CHANGED_DETAIL = "The verify code changed. Compare the code on the machine again, then accept."


class EnabledAgain(Exception):
    """Remove found the worker enabled again after its Disable (the caller answers 409)."""

    def __init__(self, detail=ENABLED_AGAIN_DETAIL):
        super().__init__(detail)
        self.detail = detail


class CodeChanged(Exception):
    """Accept carried a verify code that is not the row's current one (the caller answers 409)."""

    def __init__(self, detail=CODE_CHANGED_DETAIL):
        super().__init__(detail)
        self.detail = detail


class NameRefused(Exception):
    """A rename the rule or another worker refuses (``taken`` tells which)."""

    def __init__(self, detail, taken=False):
        super().__init__(detail)
        self.detail = detail
        self.taken = taken


def refreshed(pk):
    """Return the worker row with the joins the serializer reads, or ``None``."""
    return Worker.objects.select_related('accepted_by', 'disabled_by', 'user__auth_token').filter(pk=pk).first()


def _mark_offline_quietly(pk, now):
    """Set ``offline_since`` on an eligible worker already past the staleness, with no alert (WM-ADM-2).

    The watch's predicates, so a heartbeat in between leaves it clear.
    """
    threshold = now - timedelta(seconds=WORKER_STALENESS_SECONDS)
    Worker.objects.filter(
        eligible_q(), pk=pk, offline_since__isnull=True, last_seen__lt=threshold,
    ).update(offline_since=now)


def _current_verify_code(worker):
    """The verify code of the worker's token as it is now (a fresh query under the row lock)."""
    key = Token.objects.filter(user_id=worker.user_id).values_list('key', flat=True).first()
    return verify_code_for(key, runtime_state.manager_id)


def _accept_pending(pk, admin, verify_code, now):
    """Accept a pending row under its lock when its current code is ``verify_code``; return changed (0 or 1).

    Raises :class:`CodeChanged` otherwise (WM-ID-5).  Lock order: the admin's User row (#900), the Worker row,
    then a plain Token read.
    """
    with transaction.atomic():
        lock_acting(admin)
        locked = lock_own_rows(Worker.objects).filter(pk=pk).first()
        if locked is None or locked.approval != WorkerApproval.PENDING:
            return 0
        current = _current_verify_code(locked)
        if current is None or not hmac.compare_digest(current.encode(), verify_code.encode()):
            raise CodeChanged()
        return Worker.objects.filter(pk=pk).update(
            approval=WorkerApproval.ACCEPTED, accepted_at=now, accepted_by=admin,
        )


def accept(pk, admin, verify_code):
    """Accept a pending worker whose current verify code is ``verify_code``; an accepted one is unchanged.

    The code is compared only for a pending row (WM-ADM-1, WM-ID-5): it guards the
    approval, which an accepted row does not need again.

    Raises:
        CodeChanged: the row's current code differs (it was enrolled again since the admin looked).
    """
    now = timezone.now()
    changed = _accept_pending(pk, admin, verify_code, now)
    if changed:
        _mark_offline_quietly(pk, now)
    worker = refreshed(pk)
    # The wanted Blender builds count accepted workers with a platform: wake the runner once this
    # commits (#497).  A worker with no platform yet changes nothing wanted (a round now would sweep
    # the builds its registration is about to want); its registration wakes the runner after Accept.
    if changed and worker is not None and worker.blender_platform:
        transaction.on_commit(blender_cache_runner.reconcile_and_wake, robust=True)
    return worker


def enable(pk):
    """Clear the disabled state; the worker may claim again."""
    now = timezone.now()
    changed = Worker.objects.filter(pk=pk, disabled_at__isnull=False).update(disabled_at=None, disabled_by=None)
    if changed:
        _mark_offline_quietly(pk, now)
    return refreshed(pk)


def _disable_and_take_back(pk, admin, message):
    """WM-ADM-3 steps 1 and 2; return the worker row, ``None`` when it is gone."""
    with transaction.atomic():
        lock_acting(admin)  # User before Worker, as the account delete (#900)
        Worker.objects.filter(pk=pk, disabled_at__isnull=True).update(disabled_at=timezone.now(), disabled_by=admin)
    worker = Worker.objects.filter(pk=pk).first()
    if worker is None:
        return None
    cutoff = timezone.now()  # after step 1 committed: a later claim sees the worker disabled
    worker_reconcile.take_back_jobs(worker, cutoff, message)
    return worker


def disable(pk, admin):
    """Disable a worker, take its running jobs back and cancel its queued memory tests."""
    worker = _disable_and_take_back(pk, admin, TAKEN_BACK_DISABLED)
    if worker is None:
        return None
    cancel_pilots_of(worker)
    return refreshed(pk)


def rename(pk, new_name):
    """Rename a worker under its row lock; raise :class:`NameRefused` for a bad or taken name.

    Returns the refreshed row, ``None`` when it is gone.  A case-only change of
    the worker's own name is allowed; ``name_request_seq`` is never touched.
    """
    name = clean_worker_name(new_name)
    if name is None:
        raise NameRefused(NAME_RULE_MESSAGE)
    key = name_key(name)
    with transaction.atomic():
        locked = lock_own_rows(Worker.objects).filter(pk=pk).first()
        if locked is None:
            return None
        if Worker.objects.filter(name_key=key).exclude(pk=pk).exists():
            raise NameRefused(NAME_TAKEN_DETAIL, taken=True)
        try:
            with transaction.atomic():
                Worker.objects.filter(pk=pk).update(name=name, name_key=key)
        except IntegrityError:
            if Worker.objects.filter(name_key=key).exclude(pk=pk).exists():
                raise NameRefused(NAME_TAKEN_DETAIL, taken=True)
            raise
    return refreshed(pk)


def _remove_in_transaction(pk, guard=None):
    """Lock, requeue, decide the user, delete; return whether the worker was removed.

    ``guard`` (the watch's clean-up of stale pending workers) is called with
    the locked row and replaces the "disabled" requirement: a ``False`` answer
    leaves the worker alone.
    """
    with transaction.atomic():
        take_write_lock(Job.objects.all())  # SQLite takes its write lock now
        jobs = Job.objects.filter(Q(target_worker_id=pk) | Q(assigned_worker_id=pk))
        list(lock_own_rows(jobs).order_by('pk').values_list('pk', flat=True))
        # The Worker row right after the Job rows and before any requeue: Job, Worker, records.
        worker = lock_own_rows(Worker.objects).filter(pk=pk).first()
        if worker is None:
            return False
        if guard is not None:
            if not guard(worker):
                return False
        elif worker.disabled_at is None:
            raise EnabledAgain(ENABLED_AGAIN_DETAIL)
        for job in Job.objects.filter(assigned_worker_id=pk, status=JobStatus.RENDERING):
            requeue_uncounted(job, TAKEN_BACK_REMOVED)
        user = worker.user
        # Decided before the delete: after ``delete()`` the pk is None (WM-ADM-4).
        reusable = user is not None and _is_reusable_worker_user(user, worker.pk)
        user_id = user.pk if user is not None else None
        # The open "waiting for approval" alert has no worker to act on any more.
        Notification.objects.filter(
            worker_id=pk, kind=NotificationKind.WORKER_PENDING, acknowledged_at__isnull=True,
        ).update(acknowledged_at=timezone.now())
        # The wanted Blender builds may shrink, but only for an accepted worker with a platform (#497).
        was_wanted = worker.approval == WorkerApproval.ACCEPTED and bool(worker.blender_platform)
        worker.delete()
        if was_wanted:
            transaction.on_commit(blender_cache_runner.reconcile_and_wake, robust=True)
        if user_id is not None:
            if reusable:
                get_user_model().objects.filter(pk=user_id).delete()
            else:
                Token.objects.filter(user_id=user_id).delete()
        return True


def remove(pk, admin):
    """Remove a worker: Disable's steps, then delete it and its plain worker user.

    Returns ``False`` when the worker is gone (a second Remove), else ``True``.

    Raises:
        EnabledAgain: the worker was enabled between Disable and the delete.
    """
    if _disable_and_take_back(pk, admin, TAKEN_BACK_REMOVED) is None:
        return False
    return _remove_in_transaction(pk)


def remove_pending(pk):
    """Remove a worker that is still waiting for approval (Regenerate's option, WM-ADM-4).

    The lock-then-delete path of Remove: the row is checked again under its lock and left alone
    when it was accepted meanwhile.  Returns whether it was removed.
    """
    return _remove_in_transaction(pk, guard=lambda worker: worker.approval == WorkerApproval.PENDING)


def remove_all_pending():
    """Remove every worker waiting for approval, one transaction each; return the removed pks.

    A database error on one worker is logged (its pk, no key) and skipped, so Regenerate
    always answers with the new key and the count actually removed.
    """
    removed = []
    pks = Worker.objects.filter(approval=WorkerApproval.PENDING).order_by('pk').values_list('pk', flat=True)
    for pk in list(pks):
        try:
            if remove_pending(pk):
                removed.append(pk)
        except DatabaseError:
            logger.exception("Removing the waiting worker id=%s failed; it stays.", pk)
    return removed


def remove_if_stale_pending(pk, stale_before):
    """Remove a pending worker with no heartbeat since ``stale_before`` (WM-ENR-4).

    The lock-then-delete path of Remove, without a Disable: the row is checked
    again under its lock and left alone when it is no longer pending or stale.
    Returns whether it was removed.
    """
    def still_stale_pending(worker):
        return worker.approval == WorkerApproval.PENDING and worker.last_seen < stale_before

    return _remove_in_transaction(pk, guard=still_stale_pending)
