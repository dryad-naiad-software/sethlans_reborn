# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The reader's own time and memory bounds (Blender scenes SC-RD-5; security
review F1, F2; Blender review M1).

Kept prefixes are charged a fixed overhead per block, the scenes' DATA runs
have their own pot, and what a pot drops is reported, never lost in
silence. Caps are lowered in the test; the clock is injected.
"""
import io
import itertools

import pytest

from shared.blend_reader import BlendReadError, ReaderLimits, read_blend_file
from shared.blend_reader.blocks import OBJECT, read_blocks
from shared.blend_reader.limits import KIB, MIB, TIMEOUT_MESSAGE, Deadline
from shared.blend_reader.source import Source, open_source
from tests.unit.shared._blend_builder import BlendFile, RawBlock, struct_bytes


def _tiny_objects(count: int):
    return [RawBlock(OBJECT, 0, 0x10_0000_0000 + n, 1, 1, bytearray(b'\0')) for n in range(count)]


def test_a_non_seekable_skip_checks_the_deadline_per_mib():
    """Security review F1: skipping a body in a gzip, zstd or zip stream checks the deadline."""
    ticks = itertools.count(0, 50)
    source = Source(io.BytesIO(bytes(4 * MIB)), cap=8 * MIB, deadline=Deadline(120, clock=lambda: next(ticks)))
    with pytest.raises(BlendReadError, match=TIMEOUT_MESSAGE):
        source.skip(4 * MIB)


def test_many_tiny_blocks_are_bounded_by_the_overhead():
    """Security review F2: each kept block costs its prefix plus block_overhead."""
    blend = BlendFile.load('s45.blend')
    blend.blocks = _tiny_objects(2000) + blend.blocks
    limits = ReaderLimits(kept_total=64 * KIB)
    result = read_blocks(open_source(io.BytesIO(blend.to_bytes()), limits.max_decompressed), limits, Deadline(120))
    assert len(result.objects) <= 64 * KIB // (1 + limits.block_overhead)
    assert result.dropped[OBJECT] > 0


def test_a_long_scene_run_does_not_push_out_the_camera(tmp_path):
    """Blender review M1: the runs' pot is separate; a run past run_bytes after ToolSettings is not partial."""
    blend = BlendFile.load('s45.blend')
    shot = blend.blocks.index(blend.scene('Shot'))
    tool = next(i for i in range(shot, len(blend.blocks)) if blend.struct_of(blend.blocks[i]) == 'ToolSettings')
    filler = [RawBlock(b'DATA', blend.dna.index['CurveMapPoint'], 0x20_0000_0000 + n, 4 * KIB, 1,
                       bytearray(4 * KIB)) for n in range(100)]
    blend.blocks[tool + 1:tool + 1] = filler
    scene = read_blend_file(blend.write(tmp_path / 'scene.blend'),
                            ReaderLimits(kept_total=200 * KIB, run_bytes=64 * KIB))
    assert (scene.values['camera_name'], scene.values['cycles_samples']) == ('CamMain', 37)
    assert scene.partial is False


def test_a_run_cut_before_tool_settings_is_partial(tmp_path):
    """Blender review M1: ID properties dropped by the run's cap give null values and a partial read."""
    scene = read_blend_file(BlendFile.load('s45.blend').write(tmp_path / 'scene.blend'),
                            ReaderLimits(run_bytes=300))
    assert scene.values['cycles_samples'] is None
    assert scene.partial is True


def test_dropped_external_files_are_counted(tmp_path):
    """Blender review M1: external-file blocks dropped by the budget are reported, not lost."""
    blend = BlendFile.load('s45.blend')
    images = [struct_bytes(blend.dna, 'Image', {'name': f'//tex/{n}.png'.encode()}) for n in range(2)]
    dna_at = blend.blocks.index(blend.find(b'DNA1')[0])
    blend.blocks[dna_at:dna_at] = [RawBlock(b'IM\0\0', blend.dna.index['Image'], 0x30_0000_0000 + n, len(data), 1,
                                            bytearray(data)) for n, data in enumerate(images)]
    blend.blocks = _tiny_objects(300) + blend.blocks
    scene = read_blend_file(blend.write(tmp_path / 'scene.blend'), ReaderLimits(kept_total=64 * KIB))
    assert (scene.dropped_files, scene.partial, scene.paths) == (2, True, [])
