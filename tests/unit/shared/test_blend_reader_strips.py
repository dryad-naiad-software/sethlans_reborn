# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Sequencer strips: their files join SC-RD-7's check (Blender scenes
SC-RD-11, SC-RD-7, D8, test 5b).

``s50v.zip`` and ``s45v.blend`` hold every strip kind, saved by Blender
5.0 and 4.5. The other cases are hand-built in ``s45.blend``'s own DNA
(``StripFile``): numbered and named image strips, movies cut into
several strips, the ``StripElem`` stride and count, and the path join.
"""
import pytest

from shared.blend_reader import ReaderLimits, read_blend_file, read_zip_entry, resolve_external
from shared.blend_reader.child import read_scene
from shared.blend_reader.external import ELEMENTS, EXACT, FRAME, ExternalPath
from shared.blend_reader.resolve import CASE_ONLY, NOT_IN_ZIP, NOT_UPLOADED
from shared.blend_reader.strips import strip_layout
from tests._zstd_support import needs_zstd
from tests.unit.shared._blend_builder import SCENES, StripFile, patch_dna, set_type_length

IMAGE, META, MOVIE, SOUND, SCENE, CROSS = 0, 1, 3, 4, 2, 8
SEQ = ('//media/seq/f_0001.png', '//media/seq/f_0002.png', '//media/seq/f_0003.png')
S50V_PATHS = [
    ExternalPath('//cache/c_0001.abc', 'cache', FRAME),
    ExternalPath('//media/clip.mp4', 'movie', EXACT),   # the movie clip (MC) block and the movie strip
    ExternalPath('//media/tone.wav', 'sound', EXACT),   # the sound strip's bSound (SO) block
    ExternalPath('//media/single.png', 'image', EXACT),
    ExternalPath(SEQ[0], 'image', ELEMENTS, SEQ),
    ExternalPath('//media/slide_a.png', 'image', EXACT),
    ExternalPath('//media/slide_b.png', 'image', EXACT),
    ExternalPath('//media/inmeta.png', 'image', EXACT),  # inside the meta
    ExternalPath('//media/deep.mp4', 'movie', EXACT),   # inside the meta inside the meta
]


@needs_zstd
def test_s50v_strips_give_exactly_their_paths():
    """SC-RD-11, D8, AC-11: every strip kind (two-level meta included), each file once.

    Sound, scene, clip, mask and effect strips give no path of their own; a
    movie clip and a movie strip of one file are one path (Blender review N1).
    """
    scene = read_zip_entry(SCENES / 's50v.zip', 's50v.blend')
    assert (scene.paths, scene.unchecked, scene.dropped_files) == (S50V_PATHS, 0, 0)


@needs_zstd
def test_s50v_reply_lists_the_missing_strip_files_and_checks_everything():
    """SC-RD-11, SC-RD-7, AC-11: the left-out and the case-only image carry SC-RD-7's reasons; no "not checked"."""
    reply = read_scene({'path': str(SCENES / 's50v.zip'), 'kind': 'zip', 'blend_path': 's50v.blend'})
    assert reply['external_files'] == len(S50V_PATHS)
    assert reply['missing_files'] == [
        {'path': '//media/single.png', 'kind': 'image', 'reason': CASE_ONLY},
        {'path': '//media/slide_b.png', 'kind': 'image', 'reason': NOT_IN_ZIP},
    ]
    assert reply['warnings'] == ["2 external files are not in the upload; they will render as missing."]


@needs_zstd
def test_s50v_cache_sequence_is_found_by_another_frame():
    """SC-RD-7, D8, AC-11, #427: the real CacheFile is found by its frame rule, not only by its own file."""
    scene = read_zip_entry(SCENES / 's50v.zip', 's50v.blend')
    entries = [entry for entry in scene.entries if entry != 'cache/c_0001.abc']
    cache = [item for item in scene.paths if item.kind == 'cache']
    assert resolve_external(cache, entries, 's50v.blend')['missing_files'] == []


def test_s45v_as_a_blend_asset_lists_every_strip_path_as_not_uploaded():
    """SC-RD-11, SC-RD-7: a .blend asset has no zip, so every strip path is "not in the upload"."""
    scene = read_blend_file(SCENES / 's45v.blend')
    result = resolve_external(scene.paths, None, 's45v.blend')
    assert scene.paths == S50V_PATHS
    assert {item['reason'] for item in result['missing_files']} == {NOT_UPLOADED}


def _read(tmp_path, strips: StripFile, limits=ReaderLimits()):
    return read_blend_file(strips.blend.write(tmp_path / 'scene.blend'), limits)


NUMBERED = [b'f_%05d.exr' % frame for frame in range(1, 10_001)]


@pytest.mark.parametrize('gone, missing', [
    (None, []),
    (b'f_00500.exr', [{'path': '//render/f_00500.exr', 'kind': 'image', 'reason': NOT_IN_ZIP}]),
], ids=['all there', 'a middle frame missing'])
def test_a_numbered_strip_is_one_file_and_names_its_first_missing_element(tmp_path, gone, missing):
    """SC-RD-11, review M4: 10,000 numbered elements are one external file; each element read is looked up."""
    strips = StripFile()
    strips.link([strips.strip(IMAGE, b'//render/', NUMBERED)])
    scene = _read(tmp_path, strips)
    entries = ['render/' + name.decode() for name in NUMBERED if name != gone]
    result = resolve_external(scene.paths, entries, 'scene.blend')
    assert (len(scene.paths), scene.unchecked) == (1, 0)
    assert len(scene.paths[0].elements) == 3_912  # the 1 MiB kept prefix of the element block
    assert (result['external_files'], result['missing_files']) == (1, missing)


def test_a_movie_cut_into_three_strips_is_one_missing_entry(tmp_path):
    """SC-RD-11, review M1: duplicate strips are removed, so one missing source gives one entry."""
    strips = StripFile()
    strips.link([strips.strip(MOVIE, b'//media\\', [b'take.mp4']) for _ in range(3)])
    scene = _read(tmp_path, strips)
    missing = resolve_external(scene.paths, ['other.mp4'], 'scene.blend')['missing_files']
    assert missing == [{'path': '//media\\take.mp4', 'kind': 'movie', 'reason': NOT_IN_ZIP}]


def test_named_images_past_strip_elements_count_the_rest(tmp_path):
    """SC-RD-11: a strip that is not one sequence gives each element read; its shortfall is unchecked."""
    strips = StripFile()
    strips.link([strips.strip(IMAGE, b'//slides/', [b'intro.png', b'logo.png', b'end.png', b'credits.png'])])
    scene = _read(tmp_path, strips, ReaderLimits(strip_elements=2))
    assert [item.path for item in scene.paths] == ['//slides/intro.png', '//slides/logo.png']
    assert scene.unchecked == 2


def test_a_277_element_reads_with_its_own_stride(tmp_path):
    """SC-RD-11, F3: the stride is StripElem's DNA size (264 bytes in 2.77), never a constant."""
    strips = StripFile()
    set_type_length(strips.blend, 'StripElem', 264)
    elements = strips.elements([b'a.png', b'b.png', b'c.png'], stride=264)
    strips.link([strips.strip(IMAGE, b'//', elements=elements)])
    assert [item.path for item in _read(tmp_path, strips).paths] == ['//a.png', '//b.png', '//c.png']


@pytest.mark.parametrize('stride', [0, 200, 4097], ids=['zero', "below name's end", 'over 4 KiB'])
def test_a_stride_out_of_bounds_counts_the_scene_unchecked(tmp_path, stride):
    """SC-RD-11, F3: a StripElem stride outside name's end to 4 KiB means the strips cannot be read."""
    strips = StripFile()
    strips.link([strips.strip(IMAGE, b'//', [b'a.png'])])
    set_type_length(strips.blend, 'StripElem', stride)
    scene = _read(tmp_path, strips)
    assert (scene.paths, scene.unchecked) == ([], 1)


def test_a_zero_char_size_is_no_text(tmp_path):
    """SC-RD-11, security review S1, T1: char and StripElem sizes of 0 are refused, never a division by zero.

    The blocks are written with the changed DNA's offsets, so each scene
    reaches its strip and only the layout check stops the walk.
    """
    strips = StripFile()  # finds Scene's Editing with the file's own DNA
    blend = strips.blend
    set_type_length(blend, 'char', 0)
    set_type_length(blend, 'StripElem', 0)
    for scene_block in blend.find(b'SC\0\0'):
        blend.set(scene_block, 'ed', strips.editing.old)
    strips.link([strips.strip(IMAGE, b'//', elements=strips.elements([b'a.png'], stride=0))])
    assert blend.get(strips.editing, 'seqbase.first') != 0
    assert strip_layout(blend.dna) is None
    scene = _read(tmp_path, strips)
    assert (scene.paths, scene.unchecked) == ([], 2)  # one per scene with strips


@pytest.mark.parametrize('count, paths', [(-3, []), (1_000, ['//a.png', '//b.png', '//c.png'])],
                         ids=['negative nr', 'nr past the block'])
def test_the_element_count_comes_from_the_block_length(tmp_path, count, paths):
    """SC-RD-11, F3: readable = min(max(nr, 0), length // stride); the shortfall is never below 0."""
    strips = StripFile()
    elements = strips.elements([b'a.png', b'b.png', b'c.png'])
    elements.count = count
    strips.link([strips.strip(IMAGE, b'//', elements=elements)])
    scene = _read(tmp_path, strips)
    assert ([item.path for item in scene.paths], scene.unchecked) == (paths, 0)


def test_dir_and_name_are_cleaned_on_their_own_then_joined(tmp_path):
    """SC-RD-11, F4: each field is cut at its own NUL, so bytes after dir's NUL never reach the path."""
    strips = StripFile()
    strips.link([strips.strip(MOVIE, b'//media\0C:\\old\\stale', [b'take.mp4\0tail'])])
    assert [item.path for item in _read(tmp_path, strips).paths] == ['//media/take.mp4']


def test_a_joined_path_over_1024_characters_counts_and_is_never_cut(tmp_path):
    """SC-RD-11, F4: with a larger dir in a changed DNA, an over-long path is unchecked, not cut."""
    strips = StripFile()
    patch_dna(strips.blend, b'dir[768]', b'dir[999]')
    strips.link([strips.strip(MOVIE, b'//' + b'd' * 996, [b't' * 200 + b'.mp4'])])  # 998 + 1 + 204 > 1,024
    scene = _read(tmp_path, strips)
    assert (scene.paths, scene.unchecked) == ([], 1)


def test_sound_scene_and_effect_strips_give_no_path(tmp_path):
    """SC-RD-11: a sound strip's file is its bSound's; scene and effect strips have no file."""
    strips = StripFile()
    strips.link([strips.strip(SOUND, b'//', [b'tone.wav']), strips.strip(SCENE), strips.strip(CROSS)])
    scene = _read(tmp_path, strips)
    assert (scene.paths, scene.unchecked) == ([], 0)
