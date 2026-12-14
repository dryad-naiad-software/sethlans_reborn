# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for ``0045_job_retry`` (RT-11): ``queued_at`` starts as ``submitted_at`` and the poll-order index
replaces the old ``(status, is_paused)`` one.
"""

from datetime import datetime, timezone as dt_timezone

import pytest
from django.db import connection

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0044_job_priority')]
AFTER = [('workers', '0045_job_retry')]
SUBMITTED = datetime(2025, 3, 1, 12, 0, tzinfo=dt_timezone.utc)


@pytest.fixture
def at_0044(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


def _job_indexes():
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, 'workers_job')
    return {name: info['columns'] for name, info in constraints.items() if info['index'] and not info['unique']}


@pytest.mark.django_db(transaction=True)
def test_queued_at_is_copied_from_submitted_at_and_one_poll_index_remains(at_0044):
    """RT-11: an existing row keeps its place; ``job_poll_order_idx`` is the only index led by status, is_paused."""
    version = at_0044.get_model('workers', 'SupportedBlenderVersion').objects.create(
        major=4, minor=2, series='4.2', resolved_version='4.2.19', is_default=True)
    project = at_0044.get_model('workers', 'Project').objects.create(name='LegacyBlender', blender_version=version)
    asset = at_0044.get_model('workers', 'Asset').objects.create(
        name='LegacyScene', project=project, blend_file='assets/legacy/scene.blend')
    job = at_0044.get_model('workers', 'Job').objects.create(
        name='LegacyFrame', asset=asset, output_file_pattern='//r/f.png', submitted_at=SUBMITTED)

    apps = migrate_to(AFTER)

    assert apps.get_model('workers', 'Job').objects.get(pk=job.pk).queued_at == SUBMITTED
    led = [name for name, columns in _job_indexes().items() if columns[:2] == ['status', 'is_paused']]
    assert led == ['job_poll_order_idx']
