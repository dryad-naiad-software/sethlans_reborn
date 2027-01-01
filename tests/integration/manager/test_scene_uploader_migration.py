# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SC-4: ``asset_uploaded_by_admin`` leaves every existing scene as "not known to be an admin's" (guarded)."""
import pytest

from .migration_helpers import migrate_to, migrate_to_latest

BEFORE = [('workers', '0068_worker_log')]
AFTER = [('workers', '0069_asset_uploaded_by_admin')]


@pytest.fixture
def before(transactional_db):
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


@pytest.mark.django_db(transaction=True)
def test_an_existing_scene_in_an_admins_project_stays_guarded(before):
    """UR-SC-4: the uploader of an old row is unknown, an admin's project does not change that."""
    admin = before.get_model('auth', 'User').objects.create(username='old_admin', is_staff=True, is_superuser=True)
    version = before.get_model('workers', 'SupportedBlenderVersion').objects.create(
        major=4, minor=2, series='4.2', resolved_version='4.2.19', is_default=True)
    project = before.get_model('workers', 'Project').objects.create(
        name='OldProject', blender_version=version, owner=admin)
    asset = before.get_model('workers', 'Asset').objects.create(
        name='OldScene', project=project, blend_file='old/scene.blend')

    apps = migrate_to(AFTER)

    assert apps.get_model('workers', 'Asset').objects.get(pk=asset.pk).uploaded_by_admin is False
