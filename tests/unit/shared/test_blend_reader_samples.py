# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Square samples: ``cycles_samples`` is what Blender renders (Blender scenes
SC-RD-6, D7, test 5a).

Built from ``s45.blend``: the header version, ``FileGlobal.subversion`` and
the ``Shot`` scene's ``cycles`` group (``samples``, ``use_square_samples``)
are changed in the test. Blender squares ``samples`` when
``use_square_samples`` is set and the file is (3, 0, 25) or older; an
unset value there is its versioned default (128, or 10 up to 2.76.8).
"""
import pytest

from shared.blend_reader import read_blend_file
from tests.unit.shared._blend_builder import BlendFile, RawBlock, struct_bytes

UNSET = object()      # remove the samples child
NO_GROUP = object()   # no cycles group (the ID-property root is empty)
NO_PROPS = object()   # no ID properties at all
IDP_FLOAT = 2


def _square_child(blend: BlendFile, after: RawBlock, square) -> None:
    """Add ``use_square_samples`` (an int, or ``('float', value)``) after the child ``after``."""
    kind, value = (IDP_FLOAT, 0) if isinstance(square, tuple) else (1, square)
    body = struct_bytes(blend.dna, 'IDProperty', {'type': kind, 'name': b'use_square_samples', 'data.val': value})
    block = RawBlock(b'DATA', blend.dna.index['IDProperty'], 0x60_0000_0000, len(body), 1, bytearray(body))
    blend.blocks.insert(blend.blocks.index(after) + 1, block)
    blend.set(after, 'next', block.old)


def _build(tmp_path, version: int, subversion, samples, square=None):
    """``s45.blend`` as a file of ``version`` (and ``subversion``; ``None`` removes ``GLOB``)."""
    blend = BlendFile.load('s45.blend')
    blend.head = b'BLENDER-v%03d' % version
    if subversion is None:  # no GLOB, so the first scene is read: remove Scene, leaving Shot
        drop = (blend.find(b'GLOB')[0], blend.scene('Scene'))
        blend.blocks = [block for block in blend.blocks if block not in drop]
    else:
        blend.set(blend.find(b'GLOB')[0], 'subversion', subversion)
    shot = blend.scene('Shot')
    root = blend.by_old(blend.get(shot, 'id.properties'))
    cycles = blend.by_old(blend.get(root, 'data.group.first'))
    first = blend.by_old(blend.get(cycles, 'data.group.first'))  # samples, then feature_set
    feature_set = blend.by_old(blend.get(first, 'next'))
    if samples is NO_PROPS:
        blend.set(shot, 'id.properties', 0)
    elif samples is NO_GROUP:
        blend.set(root, 'data.group.first', 0)
    elif samples is UNSET:
        blend.set(cycles, 'data.group.first', feature_set.old)
    else:
        blend.set(first, 'data.val', samples)
    if square is not None:
        _square_child(blend, feature_set, square)
    return blend.write(tmp_path / 'scene.blend')


CASES = [
    ('2.77 squared', 277, 0, 35, 1, 1_225),
    ('3.0.25 squared', 300, 25, 35, 1, 1_225),
    ('3.0.26 not squared', 300, 26, 35, 1, 35),
    ('3.1 not squared', 301, 0, 35, 1, 35),
    ('3.0 without subversion', 300, None, 35, 1, None),
    ('negative stored value', 277, 0, -5, 1, None),
    ('unset at 2.93', 293, 0, UNSET, None, 128),
    ('unset at 2.93 squared', 293, 0, UNSET, 1, 16_384),
    ('unset at 2.76.8', 276, 8, UNSET, None, 10),
    ('unset at 2.76.8 squared', 276, 8, UNSET, 1, 100),
    ('unset at 2.76.9', 276, 9, UNSET, None, 128),
    ('unset at 2.76 without subversion', 276, None, UNSET, None, None),
    ('unset at 3.0.26', 300, 26, UNSET, None, None),
    ('squared past the cap', 277, 0, 4_097, 1, 16_777_216),
    ('square samples off', 277, 0, 35, 0, 35),
    ('square samples of another type', 277, 0, 35, ('float', 0), None),
    ('no cycles group at 2.77', 277, 0, NO_GROUP, None, 128),
    ('no ID properties at 2.77', 277, 0, NO_PROPS, None, 128),
]


@pytest.mark.parametrize('label, version, subversion, samples, square, expected', CASES,
                         ids=[case[0] for case in CASES])
def test_cycles_samples_is_what_blender_renders(tmp_path, label, version, subversion, samples, square, expected):
    """SC-RD-6, D7: the version test, range check before squaring, versioned default and the 2**24 cap.

    Blender review r2 (M2 note): a missing cycles group, or no ID properties at all, is unset too.
    """
    scene = read_blend_file(_build(tmp_path, version, subversion, samples, square))
    assert scene.values['scene_name'] == 'Shot'
    assert scene.values['cycles_samples'] == expected


def _idprop(blend: BlendFile, at: int, values: dict) -> RawBlock:
    """Insert an ``IDProperty`` block at ``at`` (in the Shot scene's run, before ``ToolSettings``)."""
    body = struct_bytes(blend.dna, 'IDProperty', values)
    old = 0x70_0000_0000 + 0x1000 * len(blend.blocks)  # the file grows by one block each time
    block = RawBlock(b'DATA', blend.dna.index['IDProperty'], old, len(body), 1, bytearray(body))
    blend.blocks.insert(at, block)
    return block


def _with_system_group(tmp_path, damage, version):
    """``s45.blend`` with header ``version`` and a second, system cycles group: Shot's user group says 37,
    its system group 77. At 500 this is a 4.x file saved again in 5.0 (the user group is stale); at 405 a
    5.0 file saved again in 4.5, whose system pointer dangles. ``damage`` changes the system group."""
    blend = BlendFile.load('s45.blend')
    blend.head = b'BLENDER-v%03d' % version
    shot = blend.scene('Shot')
    at = next(i for i in range(blend.blocks.index(shot), len(blend.blocks))
              if blend.struct_of(blend.blocks[i]) == 'ToolSettings')
    samples = _idprop(blend, at, {'type': 1, 'name': b'samples', 'data.val': 77})
    cycles = _idprop(blend, at, {'type': 6, 'name': b'cycles', 'data.group.first': samples.old})
    root = _idprop(blend, at, {'type': 6, 'data.group.first': cycles.old})
    blend.set(shot, 'id.system_properties', root.old)
    if damage == 'root not kept':
        blend.set(shot, 'id.system_properties', 0x7777_0000)
    elif damage in ('root list cycle', 'no cycles child'):
        other = _idprop(blend, at, {'type': 1, 'name': b'other'})
        blend.set(other, 'next', other.old if damage == 'root list cycle' else 0)
        blend.set(root, 'data.group.first', other.old)
    return blend.write(tmp_path / 'scene.blend')


SYSTEM_GROUP = [
    ('5.0, system group readable', 500, None, 77),
    ('5.0, system root not kept', 500, 'root not kept', None),
    ('5.0, system root list cycle', 500, 'root list cycle', None),
    ('5.0, system group without cycles', 500, 'no cycles child', None),
    ('4.5 resave, dangling system pointer', 405, 'root not kept', 37),
]


@pytest.mark.parametrize('label, version, damage, expected', SYSTEM_GROUP, ids=[case[0] for case in SYSTEM_GROUP])
def test_the_header_version_picks_the_cycles_group(tmp_path, label, version, damage, expected):
    """SC-RD-6, #428: from 5.0 a set system_properties group decides alone; unreadable or without cycles,
    it is null, never the stale 37. Blender review B2: a file saved by 4.x reads properties only."""
    values = read_blend_file(_with_system_group(tmp_path, damage, version)).values
    assert (values['scene_name'], values['cycles_samples']) == ('Shot', expected)
