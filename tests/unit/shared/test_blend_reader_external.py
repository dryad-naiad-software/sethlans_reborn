# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
External files: the path collection and ``resolve_external`` (Blender
scenes SC-RD-7, test 3).

Paths are read by DNA name: ``name`` in ``IM``, ``LI``, ``SO``, ``VF``,
``MC`` and ``filepath`` in ``CF``, ``VO``. The ``s50z.zip`` blocks are
real; the other kinds, linked, packed, generated and viewer blocks are
hand-built from ``s50c.blend``'s own DNA.
"""
import itertools
from types import SimpleNamespace

import pytest

from shared.blend_reader import BlendReadError, ReaderLimits, read_blend_file, read_zip_entry, resolve_external
from shared.blend_reader.blocks import Block
from shared.blend_reader.external import EXACT, FRAME, SEQUENCE, TILES, ExternalPath, Pointers, external_path
from shared.blend_reader.limits import TIMEOUT_MESSAGE, Deadline
from shared.blend_reader.resolve import (
    ABSOLUTE, CASE_ONLY, NOT_IN_ZIP, NOT_RELATIVE, NOT_UPLOADED, OUTSIDE,
)
from shared.blend_reader.sdna import Accessor
from tests._zstd_support import needs_zstd
from tests.unit.shared._blend_builder import SCENES, BlendFile, RawBlock, struct_bytes

ENTRIES = (
    'shots/a.blend', 'shots/tex/red.png', 'lib/props.blend', 'top.png', 'seq/f_0001.png', 'seq/f_0002.png',
    'udim/c.1001.png', 'uv/t.u1_v1.png', 'jp/x_0001.jp2',
)

RESOLVE = [
    ('//tex/red.png', EXACT, None),
    ('//../lib\\props.blend', EXACT, None),
    ('//../lib/props.blend', EXACT, None),
    ('//../top.png', EXACT, None),
    ('//../../top.png', EXACT, OUTSIDE),
    ('/home/me/top.png', EXACT, ABSOLUTE),
    ('C:\\textures\\top.png', EXACT, ABSOLUTE),
    ('\\\\host\\share\\top.png', EXACT, ABSOLUTE),
    ('//TEX/red.png', EXACT, CASE_ONLY),
    ('//../udim/c.<UDIM>.png', TILES, None),
    ('//../uv/t.<UVTILE>.png', TILES, None),
    ('//../seq/f_0007.png', SEQUENCE, None),
    ('//../SEQ/f_0001.png', SEQUENCE, CASE_ONLY),
    ('//tex/blue.png', EXACT, NOT_IN_ZIP),
    ('tex/red.png', EXACT, NOT_RELATIVE),
    ('//../jp/x_0005.jp2', SEQUENCE, None),
    ('//../udim/c.1005.png', TILES, None),
]


@pytest.mark.parametrize('path, match, reason', RESOLVE)
def test_resolve_external_sorts_each_path(path, match, reason):
    """SC-RD-7: // relative with \\ or /, .., absolute, exact case, sequences and tiles.

    Review L2: a sequence's digit run lies before the extension (x_0005.jp2);
    review L3: a tiled image saved without a token (c.1005.png) matches its tiles.
    """
    result = resolve_external([ExternalPath(path, 'image', match)], ENTRIES, 'shots/a.blend')
    expected = [] if reason is None else [{'path': path, 'kind': 'image', 'reason': reason}]
    assert result == {'external_files': 1, 'missing_files': expected, 'missing_more': 0, 'unchecked': 0}


FRAME_ENTRIES = ('cache/c_0001.abc', 'vol/v_0001_den.vdb', 'vol/smoke_0001.vdb')


@pytest.mark.parametrize('path, match, reason', [
    ('//cache/c_0002.abc', FRAME, None),
    ('//vol/smoke_0007.vdb', FRAME, None),
    ('//vol/v_0002_den.vdb', FRAME, NOT_IN_ZIP),
    ('//vol/v_0001_den.vdb', FRAME, None),
    ('//cache/c_0002.abc', EXACT, NOT_IN_ZIP),
], ids=['cache frame', 'volume frame', 'digits not at the extension', 'that file itself', 'cache not a sequence'])
def test_volume_and_cache_sequences_follow_blenders_frame_rule(path, match, reason):
    """SC-RD-7, #427: with is_sequence, any frame matches only when its digits end at the extension.

    Otherwise Blender opens the stored file, so it is matched exactly (BLI_path_frame_get).
    """
    result = resolve_external([ExternalPath(path, 'cache', match)], FRAME_ENTRIES, 'a.blend')
    assert result['missing_files'] == ([] if reason is None else [{'path': path, 'kind': 'cache', 'reason': reason}])


ARABIC = ('seq/f_\u0660\u0660\u0660\u0661.png', 'vol/v_\u0660\u0661.vdb', 'udim/c.\u0661\u0660\u0660\u0661.png')


@pytest.mark.parametrize('path, match', [
    ('//seq/f_\u0660\u0660\u0660\u0662.png', SEQUENCE),
    ('//vol/v_\u0660\u0662.vdb', FRAME),
    ('//udim/c.\u0661\u0660\u0660\u0662.png', TILES),
    ('//seq/f_0002.png', SEQUENCE),
], ids=['sequence', 'frame', 'tile', 'ASCII against non-ASCII'])
def test_non_ascii_digits_are_no_frame_numbers(path, match):
    """SC-RD-7, F5: digit runs are ASCII [0-9], as Blender's isdigit; other digits match only exactly."""
    result = resolve_external([ExternalPath(path, 'image', match)], ARABIC, 'a.blend')
    assert result['missing_files'] == [{'path': path, 'kind': 'image', 'reason': NOT_IN_ZIP}]
    exact = resolve_external([ExternalPath('//' + ARABIC[0], 'image', SEQUENCE)], ARABIC, 'a.blend')
    assert exact['missing_files'] == []


def test_sequences_are_dict_lookups_and_tiles_have_a_comparison_budget():
    """Security review F1: sequences never compare names one by one; tiles stop at pattern_checks."""
    paths = [ExternalPath('//seq/f_0009.png', 'image', SEQUENCE), ExternalPath('//udim/c.<UDIM>.png', 'image', TILES)]
    result = resolve_external(paths, ENTRIES, 'a.blend', ReaderLimits(pattern_checks=0))
    assert (result['missing_files'], result['unchecked']) == ([], 1)


def test_resolve_checks_the_deadline_on_every_path():
    """Security review F1: resolve_external stops at the read's deadline (injected clock)."""
    ticks = itertools.count(0, 50)
    deadline = Deadline(120, clock=lambda: next(ticks))
    paths = [ExternalPath(f'//gone/{n}.png', 'image') for n in range(5)]
    with pytest.raises(BlendReadError, match=TIMEOUT_MESSAGE):
        resolve_external(paths, ENTRIES, 'a.blend', ReaderLimits(), deadline)


def test_for_a_blend_asset_every_path_is_missing():
    """SC-RD-7: a .blend asset has no zip, so every unpacked path is missing."""
    paths = [ExternalPath('//tex/red.png', 'image'), ExternalPath('C:\\x.png', 'image')]
    missing = resolve_external(paths, None, 'scene.blend')['missing_files']
    assert [item['reason'] for item in missing] == [NOT_UPLOADED, ABSOLUTE]


def test_more_than_200_missing_are_counted():
    """SC-RD-7: missing_files holds at most 200 entries; missing_more counts the rest."""
    paths = [ExternalPath(f'//gone/{n}.png', 'image') for n in range(205)]
    result = resolve_external(paths, ENTRIES, 'a.blend')
    assert (result['external_files'], len(result['missing_files']), result['missing_more']) == (205, 200, 5)


@needs_zstd
def test_s50z_paths_are_read_from_the_dna_name_field():
    """SC-RD-7: IM and LI paths of a real 5.0 file; all found in its zip."""
    scene = read_zip_entry(SCENES / 's50z.zip', 's50.blend')
    assert sorted(scene.paths, key=lambda item: item.path) == [
        ExternalPath('//lib/props.blend', 'library', EXACT),
        ExternalPath('//seq/f_0001.png', 'image', SEQUENCE),
        ExternalPath('//tex/red.png', 'image', EXACT),
        ExternalPath('//udim/c.<UDIM>.png', 'image', TILES),
    ]
    assert resolve_external(scene.paths, scene.entries, 's50.blend')['missing_files'] == []


def test_a_packed_library_in_a_real_45_file_is_listed_as_packed():
    """UR-SC-3: s45p.blend's library is packed (Library.packedfile); its own libraries are opened at load."""
    paths = read_blend_file(SCENES / 's45p.blend').paths
    assert [(item.kind, item.packed) for item in paths] == [('library', True)]


@pytest.fixture(scope='module')
def dna():
    return BlendFile.load('s50c.blend').dna


LIB, FAKE = 3, 0xdeadbeef  # a kept library block's address; an address no block has

HAND_BUILT = [
    ('IM', 'Image', {'id.name': b'IM//wrong.png', 'name': b'//right.png'}, ExternalPath('//right.png', 'image')),
    ('LI', 'Library', {'name': b'//lib\\props.blend'}, ExternalPath('//lib\\props.blend', 'library')),
    ('SO', 'bSound', {'name': b'//snd/a.wav'}, ExternalPath('//snd/a.wav', 'sound')),
    ('VF', 'VFont', {'name': b'//font.ttf'}, ExternalPath('//font.ttf', 'font')),
    ('MC', 'MovieClip', {'name': b'//clip/m_001.png', 'source': 1}, ExternalPath('//clip/m_001.png', 'movie', SEQUENCE)),
    ('CF', 'CacheFile', {'filepath': b'//sim.abc'}, ExternalPath('//sim.abc', 'cache')),
    ('VO', 'Volume', {'filepath': b'//v/smoke_01.vdb', 'is_sequence': 1},
     ExternalPath('//v/smoke_01.vdb', 'volume', FRAME)),
    ('CF', 'CacheFile', {'filepath': b'//cache/c_0001.abc', 'is_sequence': 1},
     ExternalPath('//cache/c_0001.abc', 'cache', FRAME)),
    ('IM', 'Image', {'name': b'//c.1001.png', 'source': 6}, ExternalPath('//c.1001.png', 'image', TILES)),
    ('IM', 'Image', {'name': b'//linked.png', 'id.lib': LIB}, None),
    ('IM', 'Image', {'name': b'//gen.png', 'source': 4}, None),
    ('IM', 'Image', {'name': b'//viewer.png', 'source': 5}, None),
    ('IM', 'Image', {'name': b'//packed.png', 'packedfiles.first': 1}, None),
    ('IM', 'Image', {'name': b''}, None),
    ('LI', 'Library', {'name': b'//packed.blend', 'packedfile': 1}, ExternalPath('//packed.blend', 'library', packed=True)),
    ('LI', 'Library', {'name': b'//archive.blend', 'archive_parent_library': LIB},
     ExternalPath('//archive.blend', 'library', packed=True)),
    ('SO', 'bSound', {'name': b'//packed.wav', 'packedfile': 1}, None),
    ('VO', 'Volume', {'filepath': b'//packed.vdb', 'packedfile': 1}, None),
    ('VF', 'VFont', {'name': b'<builtin>'}, None),
    ('VF', 'VFont', {'name': b'//packed.ttf', 'packedfile': 1}, None),
    ('LI', 'Library', {'name': b'\\\\host\\share\\x.blend', 'id.lib': LIB},
     ExternalPath('\\\\host\\share\\x.blend', 'library', packed=True)),  # an honest Library has no id.lib
    # a pointer that resolves to no kept block is NULL to Blender: the path is judged like any other
    # (a packed or archived library is never safe, whatever its pointers; see test below)
    ('LI', 'Library', {'name': b'\\\\host\\share\\x.blend', 'packedfile': FAKE},
     ExternalPath('\\\\host\\share\\x.blend', 'library', packed=True)),
    ('LI', 'Library', {'name': b'//a.blend', 'archive_parent_library': FAKE},
     ExternalPath('//a.blend', 'library', packed=True)),
    ('IM', 'Image', {'name': b'//a.png', 'id.lib': FAKE}, ExternalPath('//a.png', 'image')),
    ('IM', 'Image', {'name': b'//a.png', 'packedfiles.first': FAKE}, ExternalPath('//a.png', 'image')),
    ('SO', 'bSound', {'name': b'//a.wav', 'packedfile': FAKE}, ExternalPath('//a.wav', 'sound')),
]


@pytest.mark.parametrize('code, struct_name, values, expected', HAND_BUILT,
                         ids=[f'{case[0]}-{index}' for index, case in enumerate(HAND_BUILT)])
def test_hand_built_blocks(dna, code, struct_name, values, expected):
    """SC-RD-7: the struct's own path field by DNA name; linked, packed, generated, viewer, builtin skipped."""
    data = struct_bytes(dna, struct_name, values)
    block = Block(code.encode() + b'\0\0', dna.index[struct_name], 1, len(data), 1, data)
    library = Block(b'LI\0\0', dna.index['Library'], LIB, 0, 1, b'')
    result = SimpleNamespace(externals=[block, library], packed={(1, 1): dna.index['PackedFile']})
    assert external_path(Accessor(dna), block, Pointers(Accessor(dna), result)) == expected


def _crafted_library(tmp_path, packed_pointer=None, dangling_data=False):
    """s45p.blend with its library's path set to a network path, its ``packedfile`` pointer replaced and
    optionally the PackedFile's ``data`` pointer made dangling."""
    blend = BlendFile.load('s45p.blend')
    library = blend.find(b'LI\0\0')[0]
    blend.set(library, 'name', b'\\\\host\\share\\x.blend')
    if packed_pointer is not None:
        blend.set(library, 'packedfile', packed_pointer)
    if dangling_data:
        blend.set(next(b for b in blend.blocks if b.code == b'DATA' and blend.struct_of(b) == 'PackedFile'),
                  'data', 0xbad)
    return blend.write(tmp_path / 'scene.blend')


@pytest.mark.parametrize('kwargs', [{'packed_pointer': 0xdeadbeef}, {'dangling_data': True}, {}],
                         ids=['fake packedfile pointer', 'dangling data pointer', 'real packed library'])
def test_a_packed_or_archived_library_is_never_safe(tmp_path, kwargs):
    """UR-SC-3: packed, resolved or not, it is listed in ``outside_files`` with the packed reason."""
    from shared.blend_reader.external import PACKED_LIBRARY_REASON
    from shared.blend_reader.outside import outside_files
    found = outside_files(read_blend_file(_crafted_library(tmp_path, **kwargs)).paths, 'scene.blend')['outside_files']
    assert [(entry['kind'], entry['reason']) for entry in found] == [('library', PACKED_LIBRARY_REASON)]


def test_a_packed_file_after_a_different_id_does_not_count(tmp_path):
    """UR-SC-3: Blender resolves an image's packed-file pointer only among the blocks after that image."""
    blend = BlendFile.load('s45p.blend')
    library = blend.find(b'LI\0\0')[0]
    packed = next(b for b in blend.blocks if b.code == b'DATA' and blend.struct_of(b) == 'PackedFile')
    image = RawBlock(b'IM\0\0', blend.dna.index['Image'], 0x5151, 0, 1,
                     bytearray(struct_bytes(blend.dna, 'Image', {'name': b'//a.png'})))
    image.length = len(image.body)
    blend.set(image, 'packedfiles.first', packed.old)  # a real PackedFile, but after the library, not this image
    blend.blocks.insert(blend.blocks.index(library), image)
    assert [item.path for item in read_blend_file(blend.write(tmp_path / 'scene.blend')).paths
            if item.kind == 'image'] == ['//a.png']
