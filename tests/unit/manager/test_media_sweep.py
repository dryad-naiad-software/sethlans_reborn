# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the start sweep of the media folder (video-output VO-DEL-6, #224 item 2):
steps 1-4 and the marker.  The time budget has its own file
(``test_media_sweep_budget.py``).

The folders, files and links are real, in a temporary ``MEDIA_ROOT``; the
database reads are mocked (``_media_sweep_helpers``).  A link's own time
cannot be set on Windows, so a link is always young here and the link test
checks what the sweep looks at, not what it would remove.
"""

import os
import uuid
from unittest.mock import ANY

import pytest
from django.db.models import Q

from tests.unit.manager import _media_sweep_helpers as sweep
from tests.unit.manager._blender_cache_links import make_link
from tests.unit.manager._media_sweep_helpers import GONE, LIVE, MANAGER, RACED, REFERENCED, YOUNG, age, make
from workers.services import media_remove, media_sweep


@pytest.fixture
def media(settings, tmp_path):
    return sweep.make_media(settings, tmp_path)


@pytest.fixture
def orm(mocker):
    return sweep.mock_orm(mocker)


def test_build_folder_is_removed(media, orm):
    """VO-DEL-6 step 1: what stopped builds left in .video-build/ goes at the start."""
    make(media, '.video-build/42/0000001.png')

    result = media_sweep.sweep_at_start()

    assert result['build_root'] is True
    assert not os.path.lexists(media / '.video-build')


@pytest.mark.parametrize('folders, written, warning', [
    ([f'assets/{LIVE}', 'assets/abcd1234', f'sequences/{uuid.UUID(GONE).hex}'], True, None),
    ([f'assets/{LIVE}', f'assets/{GONE}', f'sequences/{GONE}', f'sequences/{RACED}'], False, 3),
], ids=['no-unknown-folder', 'unknown-folders'])
def test_a_missing_marker_is_written_only_when_no_project_folder_is_unknown(
        media, orm, mocker, folders, written, warning):
    """VO-DEL-6 step 2, security review N1: a missing marker is written (INFO) only when no canonical-UUID
    folder is one the database does not know (an 8-character or dashless name is no such folder); else a
    WARNING counts them and the marker stays missing.  Either way steps 3-5 wait for a later start."""
    marker = media / media_sweep.MARKER
    marker.unlink()
    kept = make(media, *(f'{folder}/old.bin' for folder in folders))
    age(media, *(f'{folder}/old.bin' for folder in folders), *folders)
    log = mocker.patch.object(media_sweep, 'logger')

    result = media_sweep.sweep_at_start()

    assert (result['folders'], result['files'], result['left']) == (0, 0, 0)
    assert all(path.is_file() for path in kept)
    orm.versions.assert_not_called()
    if written:
        assert marker.read_text(encoding='utf-8') == MANAGER
        log.info.assert_any_call(ANY, media_sweep.MARKER, MANAGER)
        log.warning.assert_not_called()
    else:
        assert not os.path.lexists(marker)
        log.warning.assert_called_once_with(ANY, warning, media_sweep.MARKER, MANAGER)
        assert log.warning.call_args.args[0].startswith('Not claiming the media folder')


@pytest.mark.parametrize('marker, has_projects, warning', [
    ('other-manager', True, ('other-manager', MANAGER)),
    (MANAGER, False, None),
], ids=['other-marker', 'no-project'])
def test_projects_are_swept_only_in_a_media_folder_that_is_ours(media, orm, mocker, marker, has_projects, warning):
    """VO-DEL-6 step 2: another manager's marker, or a database with no project, sweeps nothing (a swapped or
    empty database never wipes the media folder) and leaves the marker as it is."""
    path = media / media_sweep.MARKER
    path.write_text(marker, encoding='utf-8')
    orm.project.objects.exists.return_value = has_projects
    names = [f'assets/{GONE}/scene.blend', f'assets/{LIVE}/old.png']
    kept = make(media, *names)
    age(media, *names, f'assets/{GONE}')
    log = mocker.patch.object(media_sweep, 'logger')

    result = media_sweep.sweep_at_start()

    assert (result['folders'], result['files']) == (0, 0)
    assert all(file.is_file() for file in kept)
    assert path.read_text(encoding='utf-8') == marker
    if warning:
        log.warning.assert_called_once_with(ANY, *warning)


@pytest.mark.parametrize('kind', ['directory', 'junction', 'symlink'])
def test_a_marker_that_is_not_a_regular_file_sweeps_nothing(media, orm, mocker, tmp_path, kind):
    """VO-DEL-6 step 2, security review N4: a folder or a link at the marker's name is never read (a link to a
    file holding this manager's id included) and nothing is swept."""
    marker = media / media_sweep.MARKER
    marker.unlink()
    elsewhere = tmp_path / 'elsewhere'
    make(elsewhere, 'id.txt')
    (elsewhere / 'id.txt').write_text(MANAGER, encoding='utf-8')
    if kind == 'directory':
        marker.mkdir()
    else:
        make_link(kind, marker, elsewhere if kind == 'junction' else elsewhere / 'id.txt')
    make(media, f'assets/{GONE}/scene.blend')
    age(media, f'assets/{GONE}/scene.blend', f'assets/{GONE}')
    log = mocker.patch.object(media_sweep, 'logger')

    assert media_sweep.media_is_ours(os.path.realpath(media)) is False

    log.warning.assert_called_once_with(ANY, media_sweep.MARKER)
    assert 'is not a regular file' in log.warning.call_args.args[0]
    assert media_sweep.sweep_at_start()['folders'] == 0
    assert (media / 'assets' / GONE / 'scene.blend').is_file()


def test_only_old_folders_of_deleted_projects_are_removed(media, orm):
    """VO-DEL-6 step 3, #927: an old canonical-UUID folder with no project goes, in assets/ and sequences/; a young
    one (29 days), a live project's, one created since the listing, an 8-character one and a dashless one stay."""
    hex_form = uuid.UUID(GONE).hex  # a deleted project's id, but not in the canonical text
    folders = [f'assets/{GONE}', f'sequences/{GONE}', f'assets/{LIVE}', f'assets/{RACED}', 'assets/abcd1234',
               f'assets/{hex_form}']
    make(media, *(f'{folder}/file.bin' for folder in folders), f'assets/{YOUNG}/file.bin')
    age(media, *(f'{folder}/file.bin' for folder in folders), *folders)
    age(media, f'assets/{YOUNG}/file.bin', f'assets/{YOUNG}', days=29)

    result = media_sweep.sweep_at_start()

    assert result['folders'] == 2
    assert not os.path.lexists(media / 'assets' / GONE)
    assert not os.path.lexists(media / 'sequences' / GONE)
    assert sorted(os.listdir(media / 'assets')) == sorted([LIVE, RACED, 'abcd1234', hex_form, YOUNG])


def test_an_old_folder_stays_while_something_in_it_is_young(media, orm, mocker):
    """#927: a folder's own time does not change when a file further down is written, so it is as old as the
    newest entry in it.  It is counted once, as kept, and the warning names both counts and the 30 days."""
    names = [f'assets/{GONE}/old.png', f'assets/{GONE}/outputs/new.png', f'assets/{LIVE}/new.png']
    kept = make(media, *names)
    age(media, names[0])
    age(media, *names[1:], days=29)
    age(media, f'assets/{GONE}/outputs', f'assets/{GONE}')
    log = mocker.patch.object(media_sweep, 'logger')

    assert media_sweep.sweep_at_start()['folders'] == 0

    assert all(path.is_file() for path in kept)
    log.warning.assert_called_once_with(ANY, 1, 1, 30)


def test_only_old_unreferenced_files_of_a_live_project_are_removed(media, orm, mocker):
    """VO-DEL-6 step 4, #224, #927: an old file no record names goes (a nested manifest.txt too); the referenced
    file (stored with forward slashes) and the folder's own manifest.txt stay; with nothing kept for its age
    there is no warning."""
    old = [REFERENCED, f'assets/{LIVE}/outputs/x/old.png', f'assets/{LIVE}/outputs/x/manifest.txt',
           f'assets/{LIVE}/manifest.txt']
    make(media, *old)
    age(media, *old)
    log = mocker.patch.object(media_sweep, 'logger')

    result = media_sweep.sweep_at_start()

    assert result['files'] == 2
    assert not os.path.lexists(media / 'assets' / LIVE / 'outputs' / 'x' / 'old.png')
    assert not os.path.lexists(media / 'assets' / LIVE / 'outputs' / 'x' / 'manifest.txt')
    for name in (REFERENCED, f'assets/{LIVE}/manifest.txt'):
        assert media.joinpath(*name.split('/')).is_file(), name
    log.warning.assert_not_called()
    orm.model._base_manager.order_by.return_value.filter.assert_called_once_with(Q(thumbnail__startswith='assets'))


@pytest.mark.parametrize('kind', ['junction', 'symlink'])
def test_orphan_file_sweep_does_not_descend_into_a_link(media, orm, mocker, tmp_path, kind):
    """VO-DEL-6 step 4, #393: a link in a live project's folder is never entered, so an old unreferenced file
    behind it is never a candidate (the link itself is young here and stays)."""
    outside = tmp_path / 'outside'
    make(outside, 'old.png')
    age(outside, 'old.png')
    (media / 'assets' / LIVE).mkdir(parents=True)
    link = media / 'assets' / LIVE / 'linked'
    make_link(kind, link, outside)
    removal = mocker.spy(media_remove, 'remove_file')

    assert media_sweep.sweep_at_start()['files'] == 0

    assert removal.call_count == 0
    assert os.path.lexists(link)
    assert (outside / 'old.png').is_file()


def test_a_failing_step_does_not_stop_the_sweep(media, orm, mocker):
    """VO-DEL-6: each step logs and swallows its own failure, so the next step and the server start go on."""
    mocker.patch('workers.video_build_files.remove_build_root', side_effect=RuntimeError('boom'))
    make(media, f'assets/{GONE}/scene.blend')
    age(media, f'assets/{GONE}/scene.blend', f'assets/{GONE}')

    result = media_sweep.sweep_at_start()

    assert result == {'build_root': None, 'folders': 1, 'files': 0, 'versions': 0, 'left': 0}
    assert not os.path.lexists(media / 'assets' / GONE)
