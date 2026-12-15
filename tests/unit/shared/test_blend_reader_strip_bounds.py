# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The sequencer walk's bounds: every cap and every shortfall counts as
``unchecked``, never an exception and never silence (Blender scenes
SC-RD-11, SC-RD-5, test 5b; security review F1, F2; Blender review M3).

Built in ``s45.blend``'s own DNA (``StripFile``); caps are lowered in the
test and the clock is injected.
"""
import io
import itertools

import pytest

from shared.blend_reader import BlendReadError, ReaderLimits, read_blend_file
from shared.blend_reader.blocks import read_blocks
from shared.blend_reader.limits import MAX_MISSES, MIB, NO_DEADLINE, TIMEOUT_MESSAGE, Deadline
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.source import open_source
from shared.blend_reader import strips as strips_module
from shared.blend_reader.strips import strip_paths
from tests.unit.shared._blend_builder import BlendFile, StripFile, patch_dna

IMAGE, META, MOVIE = 0, 1, 3
ROOMY = ReaderLimits(run_bytes=64 * MIB, runs_total=64 * MIB)


def _read(tmp_path, strips: StripFile, limits=ReaderLimits()):
    return read_blend_file(strips.blend.write(tmp_path / 'scene.blend'), limits)


def _movies(strips: StripFile, count: int):
    return [strips.strip(MOVIE, b'//', [b'm%d.mp4' % number]) for number in range(count)]


def _named(count: int, start: int = 0):
    """``count`` element names with no digits, so they are no numbered sequence."""
    def word(number):
        return ''.join(chr(97 + (number // 26 ** place) % 26) for place in range(4))
    return [(word(number) + '.png').encode() for number in range(start, start + count)]


def test_max_strips_stops_the_walk_with_one(tmp_path):
    """SC-RD-11: the walk stops at max_strips strips per file and counts one."""
    strips = StripFile()
    strips.link(_movies(strips, 5))
    scene = _read(tmp_path, strips, ReaderLimits(max_strips=3))
    assert (len(scene.paths), scene.unchecked) == (3, 1)


def test_a_meta_deeper_than_meta_depth_counts_one_and_is_not_entered(tmp_path):
    """SC-RD-11: metas nest at most meta_depth deep; a deeper one counts one and its children are not walked."""
    strips = StripFile()
    outer, inner = strips.strip(META), strips.strip(META)
    strips.link([outer])
    strips.link([strips.strip(MOVIE, b'//', [b'outer.mp4']), inner], owner=outer)
    strips.link([strips.strip(MOVIE, b'//', [b'inner.mp4'])], owner=inner)
    scene = _read(tmp_path, strips, ReaderLimits(meta_depth=1))
    assert ([item.path for item in scene.paths], scene.unchecked) == (['//outer.mp4'], 1)


def test_a_strip_list_cycle_counts_one(tmp_path):
    """SC-RD-11: a list that meets a strip already seen stops and counts one."""
    strips = StripFile()
    movies = _movies(strips, 2)
    strips.link(movies)
    strips.blend.set(movies[1], 'next', movies[0].old)
    scene = _read(tmp_path, strips)
    assert (len(scene.paths), scene.unchecked) == (2, 1)


def _run_cost(blend: BlendFile, first, last, limits: ReaderLimits) -> int:
    """What the run's pot holds for the blocks ``first`` to ``last`` (both included)."""
    stop = blend.blocks.index(last) + 1
    return sum(min(block.length, limits.data_bytes) + limits.block_overhead
               for block in blend.blocks[blend.blocks.index(first):stop])


def test_a_strip_dropped_by_the_run_pot_counts_one(tmp_path):
    """SC-RD-11, SC-RD-5: a Sequence block past the run's pot does not resolve; that branch counts one."""
    strips = StripFile()
    movies = _movies(strips, 40)
    strips.link(movies)
    blend, limits = strips.blend, ReaderLimits()
    run_start = blend.blocks[blend.blocks.index(blend.scene('Scene')) + 1]
    fits = _run_cost(blend, run_start, movies[11], limits)  # the run up to the 12th movie's Sequence, exactly
    scene = _read(tmp_path, strips, ReaderLimits(run_bytes=fits))
    assert (len(scene.paths), scene.unchecked) == (12, 1)


def test_a_dna_without_sequence_counts_a_scene_with_strips(tmp_path):
    """SC-RD-11: a strip struct missing from the file's DNA means that scene's strips cannot be read."""
    strips = StripFile()
    strips.link(_movies(strips, 1))
    patch_dna(strips.blend, b'Sequence', b'Sequencf')
    scene = _read(tmp_path, strips)
    assert (scene.paths, scene.unchecked) == ([], 1)


def test_the_deadline_is_checked_inside_the_walk(tmp_path):
    """SC-RD-11, SC-RD-5: a walk past the read's deadline fails the read with the timeout reason."""
    strips = StripFile()
    strips.link(_movies(strips, 3))
    limits = ReaderLimits()
    result = read_blocks(open_source(io.BytesIO(strips.blend.to_bytes()), limits.max_decompressed), limits, NO_DEADLINE)
    ticks = itertools.count(0, 50)
    with pytest.raises(BlendReadError, match=TIMEOUT_MESSAGE):
        strip_paths(result, Accessor(result.dna), limits, Deadline(120, clock=lambda: next(ticks)))


def test_a_shared_element_block_is_read_once(tmp_path, mocker):
    """Security review F1: 10,000 strips naming one Strip give the 3,912 names of its block once."""
    strips = StripFile()
    elements = strips.elements(_named(3_912))
    data = strips.data('Strip', {'dir': b'//', 'stripdata': elements.old})
    sequence = strips.data('Sequence', {'type': IMAGE, 'strip': data.old})
    template = bytes(sequence.body)
    copies = [strips.data('Sequence', body=template) for _ in range(9_999)]
    strips.link([sequence, *copies])
    cleaned = mocker.spy(strips_module, 'folder_text')
    scene = _read(tmp_path, strips, ROOMY)
    assert cleaned.call_count == 1  # the element block is read once, not once per strip
    assert (len(scene.paths), scene.unchecked) == (3_912, 0)


def test_element_reads_past_the_file_cap_are_counted(tmp_path):
    """Security review F1: at most strip_element_reads names per file; the rest count as unchecked."""
    strips = StripFile()
    strips.link([strips.strip(IMAGE, b'//', _named(4, start=4 * n)) for n in range(4)])
    scene = _read(tmp_path, strips, ReaderLimits(strip_element_reads=6))
    assert len(scene.paths) == 6
    assert scene.unchecked == 2 + 1 + 1  # the second strip's shortfall, then one per strip with no read


def test_accessor_misses_stay_at_their_cap():
    """SC-RD-11, F1: reads past a prefix are recorded up to MAX_MISSES and counted after that."""
    acc = Accessor(BlendFile.load('s45.blend').dna)
    for _ in range(MAX_MISSES + 5):
        assert acc.value(b'', 'Scene', 'r.cfra') is None
    assert (len(acc.misses), acc.misses_more) == (MAX_MISSES, 5)


def test_a_long_dir_is_cleaned_once_and_decodes_no_name(tmp_path, mocker):
    """Security review S2: a 1 MB dir (changed DNA) costs one clean; its 4,096 elements count as unchecked.

    (#517: no wall-clock deadline)
    """
    strips = StripFile()
    patch_dna(strips.blend, b'dir[768]', b'dir[1000000]')
    strips.link([strips.strip(IMAGE, b'd' * 1_000_000, _named(4_096))])
    cleaned = mocker.spy(strips_module, 'folder_text')
    names = mocker.spy(strips_module._Walk, '_names')
    scene = _read(tmp_path, strips, ReaderLimits(run_bytes=64 * MIB, runs_total=64 * MIB, seconds=float('inf')))
    assert (cleaned.call_count, names.call_count) == (1, 0)  # one clean of dir, no name decoded
    assert (scene.paths, scene.unchecked) == ([], 4_096)


@pytest.mark.parametrize('renames, unchecked', [
    ([(b'*ed', b'*ef')], 2),
    ([(b'*ed', b'*ef'), (b'Editing', b'Editinh')], 0),
], ids=['Editing without Scene.ed', 'no sequencer in the DNA'])
def test_a_scene_without_ed_counts_only_when_the_dna_has_a_sequencer(tmp_path, renames, unchecked):
    """Security review N1: a DNA with Editing but no Scene.ed hides any strips, so each scene counts one."""
    blend = BlendFile.load('s45.blend')
    for old, new in renames:
        patch_dna(blend, old, new)
    scene = read_blend_file(blend.write(tmp_path / 'scene.blend'))
    assert (scene.paths, scene.unchecked) == ([], unchecked)


def _pot_cost(blend: BlendFile, stop, limits: ReaderLimits) -> int:
    """What the kept-prefix pot holds before block index ``stop`` (SC blocks and objects only here)."""
    sizes = {b'SC\0\0': limits.scene_bytes, b'OB\0\0': limits.object_bytes, b'GLOB': limits.glob_bytes}
    return sum(min(block.length, sizes[block.code]) + limits.block_overhead
               for block in blend.blocks[:stop] if block.code in sizes)


def test_a_dropped_editing_block_counts_one(tmp_path):
    """Security review F2, Blender review M3: Scene.ed that does not resolve to a kept Editing counts one."""
    strips = StripFile()
    strips.link(_movies(strips, 1))
    blend, limits = strips.blend, ReaderLimits()
    run = blend.blocks.index(blend.scene('Scene'))
    editing = blend.blocks.index(strips.editing)
    cost = sum(min(block.length, limits.data_bytes) + limits.block_overhead for block in blend.blocks[run + 1:editing])
    scene = _read(tmp_path, strips, ReaderLimits(run_bytes=cost))
    assert (scene.paths, scene.unchecked) == ([], 1)


@pytest.mark.parametrize('pot', [False, True], ids=['past max_scenes', 'dropped by the pot'])
def test_a_scene_not_kept_counts_one(tmp_path, pot):
    """Security review F2: whether an SC block that was not kept has strips is unknown, so it counts one."""
    blend = BlendFile.load('s45.blend')
    second = blend.blocks.index(blend.scene('Shot'))
    limits = ReaderLimits(kept_total=_pot_cost(blend, second, ReaderLimits())) if pot else ReaderLimits(max_scenes=1)
    scene = read_blend_file(blend.write(tmp_path / 'scene.blend'), limits)
    assert (len(scene.paths), scene.unchecked) == (0, 1)
