# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-6: two uploads at once decide the limit under the user-row lock (PostgreSQL, MySQL, MariaDB)."""
import threading

import pytest
from django.db import connection

from tests.integration.manager.scene_helpers import scene_asset
from workers.models import Asset, ManagerSettings
from workers.services import scene_limit

from .helpers import make_project, make_user, needs_row_locks
from .test_lock_and_delete import in_thread, lock_waiters, wait_until

GB = 1000


def blend(size):
    return b'BLENDER-v405' + b'\x00' * (size - 12)


@needs_row_locks
@pytest.mark.django_db(transaction=True)
def test_two_uploads_at_once_only_one_fits(monkeypatch, scene_roots):
    """UR-DO-6, test 15: the second upload waits for the first's user-row lock, sees its scene, and is refused."""
    monkeypatch.setattr(scene_limit, 'BYTES_PER_GB', GB)
    ManagerSettings.objects.update_or_create(pk=1, defaults={'user_scene_limit_gb': 1})  # a flushed table has no row
    ann = make_user('ann_lock')
    project = make_project(ann, 'AnnWork')
    locked, release, outcome = threading.Event(), threading.Event(), {}

    def first():
        try:
            with scene_limit.locked_for_insert(ann, project, 600):
                scene_asset(project, 'First', content=blend(600))
                locked.set()
                release.wait(20)
        finally:
            connection.close()

    def second():
        with scene_limit.locked_for_insert(ann, project, 600):
            return 'inserted'

    holder = threading.Thread(target=first)
    waiter = in_thread(second, outcome, 'second')
    try:
        holder.start()
        assert locked.wait(10)
        waiter.start()
        if lock_waiters() is not None:  # where the database shows lock waits, prove the second upload waits
            # step 0.25: the InnoDB information_schema cache refreshes only after 100 ms without reads
            assert wait_until(lambda: lock_waiters() >= 1, step=0.25), "the second upload never waited for the first's lock"
    finally:
        release.set()
        holder.join(20)
        waiter.join(20)
    assert outcome == {'second': (400, 'scene_limit')}
    assert list(Asset.objects.filter(project=project).values_list('name', flat=True)) == ['First']
