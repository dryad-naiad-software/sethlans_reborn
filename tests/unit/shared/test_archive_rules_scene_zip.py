# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender scene-zip rule set (Blender scenes SC-ZIP-1, SC-ZIP-2,
SC-UP-4 candidates).
"""
import zipfile

import pytest

from shared.archive_rules.errors import SCENE_SUBJECT, UnsafeArchiveError
from shared.archive_rules.scene_zip import blend_candidates, open_scene_zip


def _zip(path, names, data=b'x'):
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as zf:
        for name in names:
            zf.writestr(name, data)
    return path


@pytest.mark.parametrize('names, limit, reason', [
    (['../x.blend'], 10 ** 6, r"'\.\.' component"),
    (['Café.blend', 'Café.blend'], 10 ** 6, 'duplicate name'),
    (['a.blend'], 0, 'exceeds the limit'),
], ids=['traversal', 'NFC duplicate', 'declared size over the limit'])
def test_a_broken_rule_refuses_the_scene_zip(tmp_path, names, limit, reason):
    """SC-ZIP-1, SC-ZIP-2: name rules, NFC duplicates and the declared total, named as a scene zip."""
    path = _zip(tmp_path / 'scene.zip', names)
    with pytest.raises(UnsafeArchiveError, match=reason) as caught:
        open_scene_zip(path, limit)
    assert str(caught.value).startswith(f"Unsafe {SCENE_SUBJECT}: ")


def test_candidates_are_the_blend_files_sorted(tmp_path):
    """SC-UP-4: entries ending in .blend (any case), sorted; .blend1 backups do not count."""
    path = _zip(tmp_path / 'scene.zip', ['z.blend', 'lib/A.BLEND', 'z.blend1', 'tex/a.png'])
    zf, scan = open_scene_zip(path)
    zf.close()
    assert blend_candidates(scan) == ('lib/A.BLEND', 'z.blend')
