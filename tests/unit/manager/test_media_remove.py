# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for :mod:`workers.services.media_remove` (#393).

A removal under ``MEDIA_ROOT`` removes only what it names: a link or
junction in the target's place goes as a link, never what it points to; a
link on the way to the target, or a name that is not one plain path
component, is refused with ``ValueError`` before anything is removed.
Links are real (a junction on Windows, a symbolic link where this machine
may make one); a kind the machine cannot make is skipped with the reason.
"""

import os
from unittest import mock

import pytest

from tests.unit.manager._blender_cache_links import make_link
from workers.services import media_remove

KINDS = ['junction', 'symlink']
PROJECT = '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0'
SIBLING = '1a2b3c4d-5e6f-4a5b-8c7d-9e8f7a6b5c4d'


@pytest.fixture
def media(settings, tmp_path):
    """``MEDIA_ROOT`` in tmp_path with one project's version folder and a sibling project holding a frame."""
    root = tmp_path / 'media'
    (root / 'sequences' / 'p1').mkdir(parents=True)
    (root / 'sequences' / 'p2' / '7').mkdir(parents=True)
    (root / 'sequences' / 'p2' / '7' / 'frame.png').write_bytes(b'png')
    (root / 'keep.txt').write_bytes(b'keep')
    settings.MEDIA_ROOT = str(root)
    return root


def _target_files(media):
    return sorted(str(path.relative_to(media)) for path in media.rglob('*') if path.is_file())


@pytest.mark.parametrize('kind', KINDS)
def test_link_on_the_way_is_refused_and_nothing_removed(media, kind):
    """#393: a project folder that is a link sends the removal elsewhere, so it is refused before anything goes."""
    link = media / 'sequences' / 'p3'
    make_link(kind, link, media / 'sequences' / 'p2')

    with pytest.raises(ValueError, match='resolves elsewhere'):
        media_remove.remove_folder('sequences', 'p3', '7')

    assert os.path.lexists(link)
    assert (media / 'sequences' / 'p2' / '7' / 'frame.png').is_file()


def test_folder_failure_is_logged_per_file_then_removed_at_the_next_try(media, mocker):
    """#393: a real folder goes through rmtree on its own path; a file rmtree cannot remove is logged by its
    path under MEDIA_ROOT and reported as not gone, and the next try removes the folder."""
    folder = media / 'sequences' / 'p2' / '7'

    def failing_rmtree(path, onexc):
        onexc(os.unlink, os.path.join(path, 'frame.png'), PermissionError('in use'))

    log = mocker.patch.object(media_remove, 'logger')
    with mock.patch.object(media_remove.shutil, 'rmtree', side_effect=failing_rmtree):
        assert media_remove.remove_folder('sequences', 'p2', '7') is False
    log.warning.assert_called_once_with("Could not remove %s: %s", 'sequences/p2/7/frame.png', 'PermissionError')
    assert (folder / 'frame.png').is_file()

    assert media_remove.remove_folder('sequences', 'p2', '7') is True
    assert not os.path.lexists(folder)
    assert (media / 'sequences' / 'p2').is_dir()


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('target', ['media_root', 'sibling_project'])
def test_project_folder_that_is_a_link_goes_as_a_link_only(media, kind, target):
    """VO-DEL-3, #393: the project delete removes assets/<project uuid>; when that is a link or junction to
    MEDIA_ROOT or to a sibling project's folder, only the link goes and every file behind it remains."""
    sibling = media / 'assets' / SIBLING
    sibling.mkdir(parents=True)
    (sibling / 'scene.blend').write_bytes(b'blend')
    files = _target_files(media)  # before the link exists: rglob may walk through a junction
    link = media / 'assets' / PROJECT
    make_link(kind, link, media if target == 'media_root' else sibling)

    assert media_remove.remove_folder('assets', PROJECT) is True

    assert not os.path.lexists(link)
    assert _target_files(media) == files


@pytest.mark.parametrize('kind', KINDS)
def test_remove_file_removes_a_link_as_a_link_only(media, kind):
    """#393: a link at a stored file's name goes as a link; the folder it points to keeps its files."""
    link = media / 'sequences' / 'p1' / 'out.png'
    make_link(kind, link, media / 'sequences' / 'p2' / '7')

    assert media_remove.remove_file('sequences/p1/out.png') is True

    assert not os.path.lexists(link)
    assert (media / 'sequences' / 'p2' / '7' / 'frame.png').is_file()


@pytest.mark.parametrize('name', ['../keep.txt', '.../keep.txt', '. /keep.txt', '.. /keep.txt',
                                  'C:/keep.txt', 'sequences\\p2\\7\\frame.png'],
                         ids=['dot-dot', 'three-dots', 'dot-space', 'dot-dot-space', 'drive', 'backslash'])
def test_remove_file_refuses_a_name_that_is_not_plain(media, name):
    """#393: a stored name must be plain '/'-separated parts; '..', a drive or a backslash is refused, and so
    is a part with trailing dots or spaces ('...', '. ', '.. '), which Windows reads as '.' or '..'."""
    (media.parent / 'keep.txt').write_bytes(b'outside')
    files = _target_files(media)

    with pytest.raises(ValueError, match='Not a plain file or folder name'):
        media_remove.remove_file(name)

    assert (media.parent / 'keep.txt').is_file()
    assert _target_files(media) == files
