# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Setting and lifting the hold of a version that stops graphics cards (#785; its effect: ``card_hold_rules``).

A worker that had to refuse a project because of its graphics card reports ``failure_kind="card_fault"``, and
``job_retry.record_failure`` keeps that as a ``JobFailure``.  When the rows of one version name
``HOLD_MACHINES`` different machines, the version is held.  Only rows newer than the last lift count.  A
machine is its ``Worker`` row, and a removed row counts no more: one computer enrolled anew with another id
counts as the same machine only when its old row was removed.

**Locks:** the check runs after the report has committed, in a transaction of its own that locks the Asset
row and nothing else, so it adds no step to the lock order.  Of two reports at once, the one that commits
last sees the rows of both.  When the manager stops between the commit and the check, the next card fault
sets the hold.  The lift is one conditional ``UPDATE``.
"""

import logging

from django.db import transaction
from django.utils import timezone

from ..card_hold_rules import HOLD_MACHINES
from ..models import Asset, FailureKind, JobFailure
from .lock_retry import run_with_lock_retry
from .row_locks import lock_own_rows

logger = logging.getLogger(__name__)


def _machines(asset):
    """How many different machines gave up on ``asset`` since it was last let go on."""
    faults = JobFailure.objects.filter(job__asset=asset, kind=FailureKind.CARD_FAULT, worker__isnull=False)
    if asset.card_hold_lifted_at is not None:
        faults = faults.filter(failed_at__gt=asset.card_hold_lifted_at)
    return faults.order_by().values('worker').distinct().count()


def check(asset_id):
    """Hold the version when enough machines gave it up; whether this call set the hold."""
    def _attempt():
        with transaction.atomic(durable=True):
            asset = lock_own_rows(Asset.objects.filter(pk=asset_id)).only(
                'pk', 'card_hold_since', 'card_hold_lifted_at').first()
            if asset is None or asset.card_hold_since is not None or _machines(asset) < HOLD_MACHINES:
                return False
            Asset.objects.filter(pk=asset_id).update(card_hold_since=timezone.now())
            return True

    held = run_with_lock_retry(_attempt, f'hold of asset {asset_id}')
    if held:
        logger.warning("Version %s of an Unreal project stopped the graphics cards of %d machines; no more of its "
                       "jobs are given out until an admin lets it go on.", asset_id, HOLD_MACHINES)
    return held


def check_on_commit(asset_id):
    """Run :func:`check` once the current transaction, which wrote a card fault, has committed."""
    transaction.on_commit(lambda: check(asset_id), robust=True)


def lift(asset_id):
    """Let a held version go on; ``False`` when it is not held.  Card faults before now count no more."""
    return bool(Asset.objects.filter(pk=asset_id, card_hold_since__isnull=False).update(
        card_hold_since=None, card_hold_lifted_at=timezone.now()))


def holds_of(project_id):
    """``[{'asset_id', 'name', 'since'}]``: the held versions of a project, the newest hold first."""
    rows = Asset.objects.filter(project=project_id, card_hold_since__isnull=False).order_by('-card_hold_since', '-pk')
    return [{'asset_id': pk, 'name': name, 'since': since}
            for pk, name, since in rows.values_list('pk', 'name', 'card_hold_since')]
