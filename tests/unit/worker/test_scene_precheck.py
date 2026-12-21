# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The pure-Python check of a guarded job's scene before Blender starts (UR-SC-4)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import scene_precheck
from shared.blend_reader.external import ExternalPath

BLEND = b'BLENDER-v405' + b'\0' * 8


def _scene(*paths, **flags):
    values = {'dropped_files': 0, 'unchecked': 0, 'partial': False, **flags}
    return SimpleNamespace(paths=[ExternalPath(path=p, kind=k) for k, p in paths], **values)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """A work copy of files by name; ``reads`` maps a file name to what the reader says about it."""
    reads, opened = {}, []

    def fake(path):
        opened.append(path.name)
        return reads[path.name]
    monkeypatch.setattr(scene_precheck, 'read_blend_file', fake)

    def add(name, scene=None, data=BLEND):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        if scene is not None:
            reads[target.name] = scene
    add.root, add.opened = tmp_path, opened
    return add


def _check(world, name='scene.blend'):
    return scene_precheck.check(str(world.root), str(world.root / name))


def test_a_clean_scene_passes(world):
    """UR-SC-4: the chosen .blend is read and its inside paths pass."""
    world('scene.blend', _scene(('image', '//t.png')))
    assert _check(world) is None


def test_libraries_are_followed_whatever_their_name_and_loops_end(world):
    """UR-SC-4: a library renamed ``.dat`` is read by content; a loop between libraries is read once."""
    world('scene.blend', _scene(('library', '//lib_a.dat')))
    world('lib_a.dat', _scene(('library', '//scene.blend'), ('library', '//sub/lib_b.png')))
    world('sub/lib_b.png', _scene(('image', '//../t.png')))
    assert _check(world) is None
    assert sorted(world.opened) == ['lib_a.dat', 'lib_b.png', 'scene.blend']


def test_a_file_that_is_not_linked_is_not_read(world):
    """UR-SC-4: only what Blender would load is read; an unused .blend (a zip's other file) is not."""
    world('scene.blend', _scene())
    world('other.blend', _scene(('library', '/outside.blend')))
    assert _check(world) is None and world.opened == ['scene.blend']


def test_an_outside_library_of_a_nested_file_refuses_naming_file_item_and_fix(world):
    """UR-SC-4: the file, the item and how to fix it (including packing) are in the message."""
    world('scene.blend', _scene(('library', '//lib.dat')))
    world('lib.dat', _scene(('library', '//../../x.blend')))
    message = _check(world)
    assert 'lib.dat' in message and 'library' in message and 'starting with //' in message and 'pack' in message


@pytest.mark.parametrize('data', [b'PK\x03\x04zip', b'not a blend', b''])
def test_a_library_that_is_not_a_blender_file_refuses(world, data):
    """UR-SC-4: a plain, gzip or zstd header passes; anything else is refused."""
    world('scene.blend', _scene(('library', '//lib.dat')))
    world('lib.dat', _scene(), data=data)
    assert 'not a Blender file' in _check(world)


@pytest.mark.parametrize('data', [b'\x1f\x8b rest', b'\x28\xb5\x2f\xfd rest'])
def test_a_compressed_blender_file_is_read(world, data):
    """UR-SC-4: gzip and zstd saved libraries are followed."""
    world('scene.blend', _scene(('library', '//lib.dat')))
    world('lib.dat', _scene(), data=data)
    assert _check(world) is None


def test_a_missing_library_refuses(world):
    """UR-SC-4: a library that is not in the work copy is refused."""
    world('scene.blend', _scene(('library', '//gone.blend')))
    message = _check(world)
    assert 'gone.blend' in message and 'missing' in message


def test_a_library_link_that_leads_out_is_refused(world, tmp_path_factory):
    """UR-SC-4: a link in the work copy to a file outside it is not followed."""
    outside = tmp_path_factory.mktemp('outside') / 'lib.blend'
    outside.write_bytes(BLEND)
    world('scene.blend', _scene(('library', '//lib.blend')))
    try:
        (world.root / 'lib.blend').symlink_to(outside)
    except OSError:
        pytest.skip('no symlinks here')
    assert 'leads out' in _check(world)


@pytest.mark.parametrize('flags, refused', [
    ({'dropped_files': 1}, True), ({'unchecked': 2}, True), ({'partial': True}, False)])
def test_only_unchecked_files_and_strips_refuse(world, flags, refused):
    """UR-SC-4: a read that dropped external files or strips refuses; one that dropped only objects does not."""
    world('scene.blend', _scene(**flags))
    assert bool(_check(world)) is refused


def test_the_time_limit_covers_the_whole_check(world, monkeypatch):
    """UR-SC-4: one deadline for all files."""
    world('scene.blend', _scene(('library', '//lib.blend')))
    world('lib.blend', _scene())
    monkeypatch.setattr(scene_precheck, 'TIME_LIMIT', -1.0)
    assert 'ran out of time' in _check(world)


def test_no_work_copy_or_scene_outside_it_is_an_error(tmp_path):
    """UR-SC-4: the guard never runs half."""
    with pytest.raises(ValueError):
        scene_precheck.check('', 'a.blend')
    with pytest.raises(ValueError):
        scene_precheck.check(str(tmp_path), str(tmp_path.parent / 'a.blend'))


@pytest.mark.parametrize('crafted', [False, True], ids=['real packed library', 'fake packedfile pointer'])
def test_a_packed_library_is_refused(tmp_path, crafted):
    """UR-SC-4: the real reader on a real packed library, and on one with a fake pointer and a UNC path."""
    from tests.unit.shared._blend_builder import BlendFile
    blend = BlendFile.load('s45p.blend')
    library = blend.find(b'LI\0\0')[0]
    if crafted:
        blend.set(library, 'name', b'\\\\host\\share\\x.blend')
        blend.set(library, 'packedfile', 0xdeadbeef)
    scene = blend.write(tmp_path / 'scene.blend')
    message = scene_precheck.check(str(tmp_path), str(scene))
    assert 'scene.blend' in message and 'packed or archived library cannot be checked' in message
