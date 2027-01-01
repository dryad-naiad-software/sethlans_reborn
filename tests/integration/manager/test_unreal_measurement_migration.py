# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Integration tests for ``0022_unreal_measurement`` (Unreal foundation FR-PM-1,
FR-MR-6): forward fills the key hashes of existing Unreal rows and creates
no pilot; reverse is refused before any DDL while a measurement or a pilot
job exists. One trip through the migrations serves all of it, each part as a subtest.
"""

import importlib

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from shared.unreal.validation import overrides_sha256, target_sha256

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0021_unreal_renderer_foundation')]
AFTER = [('workers', '0022_unreal_measurement')]
DDL_MARKERS = ('CREATE', 'ALTER', 'DROP')
BUILD = '5.8.4-58902052'
SETTINGS = {'unreal.map': '/Game/M.M', 'unreal.sequence': '/Game/S.S', 'unreal.preset': '/Game/P.P'}


@pytest.fixture
def at_0021(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


def _seed(apps):
    Project = apps.get_model('workers', 'Project')
    Asset = apps.get_model('workers', 'Asset')
    Job = apps.get_model('workers', 'Job')
    project = Project.objects.create(name='LegacyUnreal', renderer='UNREAL', engine_build=BUILD,
                                     unreal_cvar_overrides={'r.Streaming.PoolSize': '3000'})
    asset = Asset.objects.create(name='LegacyArchive', project=project, source_type='shared_project',
                                 archive_path='in/x.zip', uproject_path='S/S.uproject', archive_sha256='ab' * 32)
    job = Job.objects.create(name='LegacyStill', asset=asset, renderer='UNREAL', engine_build=BUILD,
                             output_file_pattern='//r/f.png', render_settings=SETTINGS)
    return project.pk, job.pk


def _project_columns():
    with connection.cursor() as cursor:
        return {c.name for c in connection.introspection.get_table_description(cursor, 'workers_project')}


def _make_pilot(apps):
    apps.get_model('workers', 'Job').objects.filter(name='LegacyStill').update(unreal_kind='pilot')


def _make_record(apps):
    asset = apps.get_model('workers', 'Asset').objects.get(name='LegacyArchive')
    apps.get_model('workers', 'UnrealMeasurement').objects.create(
        project_id=asset.project_id, asset=asset, overrides_sha256='a' * 64, target_sha256='b' * 64,
        engine_build=BUILD, map='/Game/M.M', sequence='/Game/S.S', preset='/Game/P.P')


def _check_hashes_filled_and_no_pilot(apps, project_pk, job_pk):
    project = apps.get_model('workers', 'Project').objects.get(pk=project_pk)
    job = apps.get_model('workers', 'Job').objects.get(pk=job_pk)
    assert project.unreal_overrides_sha256 == overrides_sha256({'r.Streaming.PoolSize': '3000'})
    assert job.unreal_target_sha256 == target_sha256(BUILD, '/Game/M.M', '/Game/S.S', '/Game/P.P')
    assert job.unreal_kind == 'render'
    assert apps.get_model('workers', 'UnrealMeasurement').objects.count() == 0


def _check_reverse_refused_before_any_ddl():
    with CaptureQueriesContext(connection) as ctx:
        with pytest.raises(RuntimeError, match='Cannot unapply 0022_unreal_measurement'):
            migrate_to(BEFORE)
    assert [q['sql'] for q in ctx.captured_queries if q['sql'].upper().startswith(DDL_MARKERS)] == []


@pytest.mark.django_db(transaction=True)
def test_forward_fills_the_hashes_and_reverse_is_refused_while_results_exist(at_0021, subtests, monkeypatch):
    project_pk, job_pk = _seed(at_0021)
    apps = migrate_to(AFTER)
    with subtests.test('hashes filled, no pilot made'):
        _check_hashes_filled_and_no_pilot(apps, project_pk, job_pk)

    for kind, make in (('pilot', _make_pilot), ('record', _make_record)):
        with subtests.test('reverse refused before any DDL', kind=kind):
            try:
                make(apps)
                _check_reverse_refused_before_any_ddl()
            finally:
                migrate_to(AFTER)  # nothing to do unless the reverse was wrongly allowed
                apps.get_model('workers', 'UnrealMeasurement').objects.all().delete()
                apps.get_model('workers', 'Job').objects.update(unreal_kind='render')

    with subtests.test('reverse succeeds without measurements'):
        apps = migrate_to(BEFORE)
        assert apps.get_model('workers', 'Project').objects.filter(pk=project_pk).exists()
        assert 'unreal_overrides_sha256' not in _project_columns()

    with subtests.test('SQLite < 3.35.5: the column is dropped by rebuilding the table'):
        if connection.vendor != 'sqlite':
            pytest.skip('only SQLite can lack DROP COLUMN')
        migrate_to(AFTER)
        with monkeypatch.context() as patch:
            patch.setattr(connection.features, 'can_alter_table_drop_column', False)
            apps = migrate_to(BEFORE)
        project = apps.get_model('workers', 'Project').objects.get(pk=project_pk)
        assert project.unreal_cvar_overrides == {'r.Streaming.PoolSize': '3000'}
        columns = _project_columns()
        assert 'unreal_overrides_sha256' not in columns and 'engine_build' in columns


def test_guard_is_the_last_forward_operation():
    module = importlib.import_module('workers.migrations.0022_unreal_measurement')
    last = module.Migration.operations[-1]
    assert last.code.__name__ == 'noop' and last.reverse_code is module.reverse_guard
