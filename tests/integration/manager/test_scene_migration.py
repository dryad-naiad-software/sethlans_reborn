# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene migration ``0038_asset_scene_fields`` (Blender scenes SC-UP-3,
SC-AS-1, test 13): it deletes the scene files old rows kept under the
public ``MEDIA_ROOT``, by each row's stored name, and nothing else; the
rows keep no hash, so they get no jobs.
"""
import logging
import uuid

import pytest
from django.core.management import call_command

from .migration_helpers import migrate_to, migrate_to_latest
from .scene_links import folder_link

BEFORE = [('workers', '0037_animation_videos')]
AFTER = [('workers', '0038_asset_scene_fields')]


@pytest.fixture
def at_0037(transactional_db, settings, tmp_path):
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    try:
        yield migrate_to(BEFORE)
    finally:
        migrate_to_latest()


def _project(apps, name):
    version, _ = apps.get_model('workers', 'SupportedBlenderVersion').objects.get_or_create(
        series='4.5', defaults={'resolved_version': '4.5.8', 'major': 4, 'minor': 5})
    return apps.get_model('workers', 'Project').objects.create(name=name, blender_version=version)


def _file(media, name, data=b'BLENDER'):
    path = media.joinpath(*name.split('/'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_old_scene_files_go_and_nothing_else(at_0037, tmp_path):
    """SC-UP-3: ``assets/<8>/<file>`` and ``assets/<uuid>/<file>`` go; outputs and other rows' files stay."""
    media = tmp_path / 'media'
    Asset = at_0037.get_model('workers', 'Asset')
    project = _project(at_0037, 'MigProject')
    canonical = str(uuid.UUID(str(project.pk)))
    old8 = f'assets/{canonical[:8]}/aaaa1111.blend'
    new36 = f'assets/{canonical}/bbbb2222.blend'
    Asset.objects.create(project=project, name='Old8', blend_file=old8)
    Asset.objects.create(project=project, name='New36', blend_file=new36)
    Asset.objects.create(project=project, name='Deep', blend_file=f'assets/{canonical}/outputs/x.png')
    gone = [_file(media, old8), _file(media, new36)]
    kept = [_file(media, f'assets/{canonical}/outputs/x.png'), _file(media, f'assets/{canonical}/thumbnails/t.png'),
            _file(media, f'assets/{canonical}/cccc3333.blend')]

    apps = migrate_to(AFTER)

    assert not any(path.exists() for path in gone)
    assert all(path.exists() for path in kept)
    rows = apps.get_model('workers', 'Asset').objects.order_by('name').values_list('name', 'scene_sha256')
    assert list(rows) == [('Deep', ''), ('New36', ''), ('Old8', '')]


def test_a_linked_project_folder_removes_nothing_behind_the_link(at_0037, tmp_path):
    """SC-UP-3: the parent's ``realpath`` must be the unresolved folder; a link there stops the removal."""
    media = tmp_path / 'media'
    Asset = at_0037.get_model('workers', 'Asset')
    project = _project(at_0037, 'LinkProject')
    target = tmp_path / 'elsewhere'
    victim = _file(target, 'dddd4444.blend')
    (media / 'assets').mkdir(parents=True)
    folder_link(target, media / 'assets' / 'linked08')
    Asset.objects.create(project=project, name='Linked', blend_file='assets/linked08/dddd4444.blend')

    migrate_to(AFTER)

    assert victim.exists()


@pytest.fixture
def migration_log(monkeypatch):
    """The ``workers.migrations`` records as ``(level, message)`` (caplog misses ``workers.*``)."""
    records = []
    logger = logging.getLogger('workers.migrations')
    for level in ('info', 'warning'):
        monkeypatch.setattr(logger, level, lambda msg, *args, _l=level: records.append((_l, msg % args)))
    return records


def test_a_linked_assets_folder_below_media_root_is_followed(at_0037, tmp_path, migration_log):
    """D-M7: ``media_remove``'s rule: ``assets`` may be a link whose real path stays below MEDIA_ROOT."""
    media = tmp_path / 'media'
    Asset = at_0037.get_model('workers', 'Asset')
    project = _project(at_0037, 'LinkedStore')
    real_store = media / 'real-assets'
    old = _file(real_store, 'eeee5555/ffff6666.blend')
    folder_link(real_store, media / 'assets')
    Asset.objects.create(project=project, name='ViaLink', blend_file='assets/eeee5555/ffff6666.blend')

    migrate_to(AFTER)

    assert not old.exists()
    assert migration_log == [('info', 'Scene migration: removed 1 old scene files under MEDIA_ROOT; skipped none.')]


def test_skipped_and_removed_counts_are_logged(at_0037, tmp_path, migration_log):
    """D-M7: a skipped file (link on the way, or not an old scene name) is counted and logged at WARNING."""
    media = tmp_path / 'media'
    Asset = at_0037.get_model('workers', 'Asset')
    project = _project(at_0037, 'Counted')
    _file(media, 'assets/aaaa0000/one.blend')
    (media / 'assets').mkdir(parents=True, exist_ok=True)
    victim = _file(tmp_path / 'outside', 'two.blend')
    folder_link(tmp_path / 'outside', media / 'assets' / 'linked09')
    Asset.objects.create(project=project, name='Plain', blend_file='assets/aaaa0000/one.blend')
    Asset.objects.create(project=project, name='Linked', blend_file='assets/linked09/two.blend')
    Asset.objects.create(project=project, name='Other', blend_file='elsewhere/three.blend')
    Asset.objects.create(project=project, name='Missing', blend_file='assets/aaaa0000/gone.blend')

    migrate_to(AFTER)

    assert victim.exists()
    [(level, message)] = migration_log
    assert level == 'warning'
    assert message.startswith('Scene migration: removed 1 old scene files under MEDIA_ROOT; skipped 2 ')


@pytest.mark.django_db
def test_makemigrations_check_is_clean():
    """AC-10: the models and migrations agree."""
    call_command('makemigrations', 'workers', '--check', '--dry-run', verbosity=0)
