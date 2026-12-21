# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The files a scene names outside its own folder (UR-SC-3): each kind of outside path."""
from shared.blend_reader.external import ELEMENTS, ExternalPath
from shared.blend_reader.outside import MAX_OUTSIDE, outside_files


def _paths(*names, kind='image'):
    return [ExternalPath(path=name, kind=kind) for name in names]


def _found(paths, blend_path='scene.blend'):
    return [entry['path'] for entry in outside_files(paths, blend_path)['outside_files']]


def test_an_outside_path_is_reported():
    """UR-SC-3: a path the text rule refuses is listed."""
    assert _found(_paths('C:\\art\\tex.png')) == ['C:\\art\\tex.png']


def test_an_inside_path_is_not_reported():
    """UR-SC-3: a ``//`` path that stays inside the scene's folder passes, a missing file included."""
    assert _found(_paths('//textures/tex.png')) == []


def test_a_zip_scene_may_climb_to_the_zip_root_but_not_past_it():
    """UR-SC-3: the zip is the scene's folder, so ``//../tex.png`` from ``sub/scene.blend`` is inside it."""
    assert _found(_paths('//../tex.png'), 'sub/scene.blend') == []
    assert _found(_paths('//../../tex.png'), 'sub/scene.blend') == ['//../../tex.png']


def test_a_numbered_strip_is_checked_element_by_element():
    """UR-SC-3: one outside element names the strip's path."""
    strip = ExternalPath(path='//s/a_0001.png', kind='image', match=ELEMENTS,
                         elements=('//s/a_0001.png', '//../../a_0002.png'))
    assert _found([strip]) == ['//../../a_0002.png']


def test_the_list_keeps_the_kind_and_a_reason_and_is_capped():
    """UR-SC-3: ``{"path", "kind", "reason"}`` entries, at most ``MAX_OUTSIDE``."""
    entry = outside_files(_paths('/x/lib.blend', kind='library'), 'scene.blend')['outside_files'][0]
    assert entry == {'path': '/x/lib.blend', 'kind': 'library',
                     'reason': 'it is not relative to the scene (it must start with //)'}
    assert len(_found(_paths(*[f'/x/{i}.png' for i in range(MAX_OUTSIDE + 20)]))) == MAX_OUTSIDE


def test_a_path_that_lost_a_character_to_the_text_rule_is_refused():
    """UR-SC-3: the check runs on the raw text, so a path held together by a removed invisible character fails."""
    from shared.blend_reader.text import text_from_bytes
    altered = text_from_bytes('//a\u200b/../../x.png'.encode('utf-8'), 200)
    plain = text_from_bytes(b'//a/x.png', 200)
    assert _found(_paths(altered)) == [str(altered)] and _found(_paths(plain)) == []
