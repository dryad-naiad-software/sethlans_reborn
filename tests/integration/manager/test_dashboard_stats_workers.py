# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Worker management WM-ST-3: the dashboard's active-worker count uses the eligible states."""

from datetime import timedelta

import pytest
from django.utils import timezone

from workers.constants import WORKER_STALENESS_SECONDS
from workers.models import Worker

pytestmark = pytest.mark.django_db


def test_active_counts_only_eligible_workers_heard_from_within_the_staleness(admin_client, make_worker_client):
    make_worker_client('fresh')
    stale, _c, _t = make_worker_client('stale')
    Worker.objects.filter(pk=stale.pk).update(last_seen=timezone.now() - timedelta(seconds=WORKER_STALENESS_SECONDS + 30))
    disabled, _c, _t = make_worker_client('disabled')
    Worker.objects.filter(pk=disabled.pk).update(disabled_at=timezone.now())
    pending, _c, _t = make_worker_client('pending')
    Worker.objects.filter(pk=pending.pk).update(approval='pending')

    workers = admin_client.get('/api/stats/').json()['workers']

    assert workers == {'total': 4, 'active': 1}
