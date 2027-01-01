# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the folder removal and start sweep of
:mod:`workers.services.sequence_delete` (#393).

A version folder that is a link goes as a link, never what it points to,
and the sweep never enters a project folder that is a link or junction.
No database: the model is mocked where a query runs; the folders and links
are real, under tmp_path.
"""

import os

import pytest

from tests.unit.manager._blender_cache_links import make_link
from tests.unit.manager._media_sweep_helpers import age
from workers.services import sequence_delete
from workers.services.media_sweep_age import SweepBudget

KINDS = ['junction', 'symlink']


def _files(folder):
    return sorted(str(path.relative_to(folder)) for path in folder.rglob('*') if path.is_file())


@pytest.mark.parametrize('kind', KINDS)
@pytest.mark.parametrize('target', ['media_root', 'sibling_project'])
def test_remove_folder_removes_a_linked_version_folder_as_a_link_only(settings, tmp_path, kind, target):
    """#393: the version delete's own removal, with nothing patched: a version folder linked to MEDIA_ROOT
    or to a sibling project's folder goes as a link; every file behind it remains."""
    media = tmp_path / 'media'
    (media / 'sequences' / 'p1').mkdir(parents=True)
    (media / 'sequences' / 'p2' / '7').mkdir(parents=True)
    (media / 'sequences' / 'p2' / '7' / 'frame.png').write_bytes(b'png')
    (media / 'keep.txt').write_bytes(b'keep')
    settings.MEDIA_ROOT = str(media)
    files = _files(media)
    link = media / 'sequences' / 'p1' / '5'
    make_link(kind, link, media if target == 'media_root' else media / 'sequences' / 'p2')

    assert sequence_delete._remove_folder('p1', 5) is True

    assert _files(media) == files
    assert not os.path.lexists(link)


@pytest.mark.parametrize('kind', KINDS)
def test_sweep_skips_a_linked_project_folder(settings, tmp_path, mocker, kind):
    """#393: a linked project folder is skipped (never entered); only the real project's orphan is removed
    and the link's target keeps its version folder."""
    media = tmp_path / 'media'
    root = media / 'sequences'
    (root / 'real' / '5').mkdir(parents=True)
    age(root, 'real/5')
    target = media / 'elsewhere'
    (target / '7').mkdir(parents=True)
    (target / '7' / 'frame.png').write_bytes(b'png')
    make_link(kind, root / 'linked', target)
    settings.MEDIA_ROOT = str(media)
    mocker.patch.object(sequence_delete, 'checked_path', return_value=str(root))
    model = mocker.patch.object(sequence_delete, 'SequenceSubmission')
    model.objects.exists.return_value = True
    model.objects.filter.return_value.values_list.return_value = []
    removal = mocker.spy(sequence_delete, '_remove_folder')

    assert sequence_delete.remove_orphan_folders(SweepBudget(60)) == 1

    assert [call.args for call in removal.call_args_list] == [('real', 5)]
    assert not os.path.lexists(root / 'real' / '5')
    assert os.path.lexists(root / 'linked')
    assert (target / '7' / 'frame.png').is_file()


def test_sweep_with_a_spent_budget_counts_instead_of_removing(settings, tmp_path, mocker):
    """VO-DEL-6 step 5, concurrency review N1: once the start sweep's budget is spent, each orphan version
    folder is counted in ``left`` and kept for the next start."""
    root = tmp_path / 'media' / 'sequences'
    (root / 'p1' / '5').mkdir(parents=True)
    (root / 'p1' / '6').mkdir()
    age(root, 'p1/5', 'p1/6')
    settings.MEDIA_ROOT = str(tmp_path / 'media')
    mocker.patch.object(sequence_delete, 'checked_path', return_value=str(root))
    model = mocker.patch.object(sequence_delete, 'SequenceSubmission')
    model.objects.exists.return_value = True
    model.objects.filter.return_value.values_list.return_value = []
    budget = SweepBudget(0)

    assert sequence_delete.remove_orphan_folders(budget) == 0

    assert budget.left == 2
    assert sorted(os.listdir(root / 'p1')) == ['5', '6']
