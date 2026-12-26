# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests: ``0058_unreal_streaming_second_test`` (#732).

Results stored before it keep their verdict and are not sent to a second
test (no data step); the reverse drops only its own columns.
"""

import pytest
from django.db import connection

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0057_job_name_length')]
AFTER = [('workers', '0058_unreal_streaming_second_test')]
COLUMNS = {'streaming_forced', 'streaming_reserve_mb'}


def _columns():
    with connection.cursor() as cursor:
        table = connection.introspection.get_table_description(cursor, 'workers_unrealmeasurement')
        return {column.name for column in table}


@pytest.fixture
def at_0057(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
def test_an_old_result_keeps_its_verdict_both_ways(at_0057):
    model = at_0057.get_model
    project = model('workers', 'Project').objects.create(name='StMigration', renderer='UNREAL',
                                                         engine_build='5.8.4-58902052')
    asset = model('workers', 'Asset').objects.create(
        name='StArchive', project=project, source_type='shared_project', archive_path='in/x.zip',
        uproject_path='S/S.uproject', archive_sha256='ab' * 32)
    pk = model('workers', 'UnrealMeasurement').objects.create(
        project=project, asset=asset, overrides_sha256='a' * 64, target_sha256='b' * 64, engine_build='5.8.4-58902052',
        map='/Game/M.M', sequence='/Game/S.S', preset='/Game/P.P', current=True, verdict='does_not_fit',
        verdict_source='pilot', lower_bound_mb=23100).pk
    before = _columns()
    record = migrate_to(AFTER).get_model('workers', 'UnrealMeasurement').objects.get(pk=pk)
    assert (record.verdict, record.stale_reason, record.streaming_forced, record.streaming_reserve_mb) == (
        'does_not_fit', '', False, 0)
    assert _columns() == before | COLUMNS
    record = migrate_to(BEFORE).get_model('workers', 'UnrealMeasurement').objects.get(pk=pk)
    assert (record.verdict, record.lower_bound_mb, _columns()) == ('does_not_fit', 23100, before)
