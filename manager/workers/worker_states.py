# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker state predicates (worker management WM-ST-3).

``is_active`` no longer means anything; a worker takes work when it is
accepted and not disabled.  Every reader uses these helpers, so the rule is
written once.  ``prefix`` reaches the worker through a relation, e.g.
``eligible_q('worker__')``.
"""

from datetime import timedelta

from django.db.models import Q

from .constants import WORKER_STALENESS_SECONDS
from .constants_worker import WorkerApproval


def accepted_q(prefix=''):
    """Return the filter for workers an admin accepted."""
    return Q(**{f'{prefix}approval': WorkerApproval.ACCEPTED})


def is_eligible(worker):
    """Return whether the loaded ``worker`` may take work: accepted and not disabled."""
    return worker.approval == WorkerApproval.ACCEPTED and worker.disabled_at is None


def eligible_q(prefix=''):
    """Return the filter for workers that may take work: accepted and not disabled."""
    return accepted_q(prefix) & Q(**{f'{prefix}disabled_at__isnull': True})


def online_q(now, prefix=''):
    """Return the filter for eligible workers heard from within the staleness window (dashboard and public count)."""
    threshold = now - timedelta(seconds=WORKER_STALENESS_SECONDS)
    return eligible_q(prefix) & Q(**{f'{prefix}last_seen__gte': threshold})


def available_q(now, prefix=''):
    """Return the filter for workers that can render now: online and with no hold (RT-5).

    A worker whose reported ``hold`` is ``paused``, ``outside_hours`` or ``in_use`` is not
    available, like an offline one.
    """
    return online_q(now, prefix) & Q(**{f'{prefix}hold__isnull': True})
