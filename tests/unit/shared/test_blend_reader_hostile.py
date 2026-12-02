# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Hostile ``.blend`` input built in the test (Blender scenes SC-RD-3,
SC-RD-4, SC-RD-5, test 2).

Each case gives a clean ``BlendReadError`` or ``None`` values, never
another exception out of the reader.
"""
import dataclasses
import gzip
import itertools
import zipfile

import pytest

from shared.blend_reader import BlendReadError, ReaderLimits, read_blend_file, read_zip_entry
from shared.blend_reader.limits import TIMEOUT_MESSAGE
from tests.unit.shared._blend_builder import SCENES, BlendFile


def _s45() -> bytes:
    return (SCENES / 's45.blend').read_bytes()


def _longer_than_input() -> bytes:
    blend = BlendFile(_s45())
    blend.blocks[0].length = 2 ** 31 - 1
    return blend.to_bytes()


def _no_dna() -> bytes:
    blend = BlendFile(_s45())
    blend.blocks = [block for block in blend.blocks if block.code != b'DNA1']
    return blend.to_bytes()


ERRORS = [
    ('truncated header', lambda: b'BLENDER-v4', {}, 'truncated header'),
    ('big-endian header', lambda: b'BLENDER-V405' + _s45()[12:], {}, r'\(big-endian\)'),
    ('future header', lambda: b'BLENDER17-02v0500' + _s45()[12:], {}, 'unsupported .blend header'),
    ('not a blend', lambda: b'PK\x03\x04' + bytes(40), {}, 'unsupported .blend header'),
    ('block longer than the input', _longer_than_input, {}, 'longer than the rest of the input'),
    ('too many blocks', _s45, {'max_blocks': 3}, 'more than 3 blocks'),
    ('no DNA1', _no_dna, {}, 'no DNA1'),
    ('decompressed over the cap', lambda: gzip.compress(_s45()), {'max_decompressed': 4096}, 'larger than 4096'),
]


@pytest.mark.parametrize('label, build, limits, message', ERRORS, ids=[case[0] for case in ERRORS])
def test_hostile_input_is_a_clean_error(tmp_path, label, build, limits, message):
    """SC-RD-3, SC-RD-4, SC-RD-5: unreadable input raises BlendReadError only."""
    path = tmp_path / 'scene.blend'
    path.write_bytes(build())
    with pytest.raises(BlendReadError, match=message):
        read_blend_file(path, dataclasses.replace(ReaderLimits(), **limits))


def test_the_deadline_is_checked_on_every_block(tmp_path):
    """SC-RD-5: the child stops at its deadline (injected clock)."""
    path = tmp_path / 'scene.blend'
    path.write_bytes(_s45())
    ticks = itertools.count(0, 50)
    with pytest.raises(BlendReadError, match=TIMEOUT_MESSAGE):
        read_blend_file(path, ReaderLimits(), clock=lambda: next(ticks))


@pytest.mark.parametrize('delta', [16, -16], ids=['too few bytes', 'too many bytes'])
def test_a_zip_entry_whose_size_lies_fails_the_read(tmp_path, delta):
    """SC-RD-3: too many or too few bytes for the zip entry fail the read."""
    path = tmp_path / 'scene.zip'
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_STORED) as zf:
        zf.writestr('s45.blend', _s45())
    data = bytearray(path.read_bytes())
    central = data.rfind(b'PK\x01\x02')
    size_at = central + 24  # uncompressed size in the central directory header
    size = int.from_bytes(data[size_at:size_at + 4], 'little')
    data[size_at:size_at + 4] = (size + delta).to_bytes(4, 'little')
    path.write_bytes(bytes(data))
    with pytest.raises(BlendReadError):
        read_zip_entry(path, 's45.blend')


def test_past_the_kept_total_values_are_null(tmp_path):
    """SC-RD-5: prefixes past the kept total are dropped and their values are null."""
    path = tmp_path / 'scene.blend'
    path.write_bytes(_s45())
    values = read_blend_file(path, ReaderLimits(kept_total=0)).values
    assert values['scene_name'] is None and values['frame_start'] is None
    assert values['scene_count'] == 2


def test_a_field_beyond_its_prefix_is_null(tmp_path):
    """SC-RD-5: a field past the kept prefix is null and recorded, never read out of bounds."""
    path = tmp_path / 'scene.blend'
    path.write_bytes(_s45())
    scene = read_blend_file(path, ReaderLimits(scene_bytes=256))
    assert scene.values['scene_name'] == 'Shot'
    assert scene.values['frame_start'] is None
    assert 'Scene.r.sfra' in scene.misses


def test_a_list_cycle_stops_the_walk(tmp_path):
    """SC-RD-5: a list walk that meets a pointer already seen gives null."""
    blend = BlendFile(_s45())
    root = blend.by_old(blend.get(blend.scene('Shot'), 'id.properties'))
    cycles = blend.by_old(blend.get(root, 'data.group.first'))
    feature_set = blend.by_old(blend.get(blend.by_old(blend.get(cycles, 'data.group.first')), 'next'))
    blend.set(cycles, 'data.group.first', feature_set.old)
    blend.set(feature_set, 'next', feature_set.old)
    values = read_blend_file(blend.write(tmp_path / 'scene.blend')).values
    assert values['cycles_samples'] is None
    assert values['cycles_feature_set'] == 'EXPERIMENTAL'
