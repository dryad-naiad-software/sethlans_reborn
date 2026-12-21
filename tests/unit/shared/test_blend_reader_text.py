# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Bidi and control characters are stripped from names and paths (Blender
scenes SC-RD-6 text rule, SC-RD-7, test 5).
"""
from types import SimpleNamespace

import pytest

from shared.blend_reader import read_blend_file
from shared.blend_reader.blocks import Block
from shared.blend_reader.external import Pointers, external_path
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.text import NAME_CHARS, PATH_CHARS, text_from_bytes
from tests.unit.shared._blend_builder import BlendFile, struct_bytes

BIDI = ['؜', '‎', '‏', '‪', '‮', '⁦', '⁩']


@pytest.mark.parametrize('raw, expected', [
    (b'Shot\x00stale tail', 'Shot'),
    (('a' + ''.join(BIDI) + 'b').encode(), 'ab'),
    (b'a\x01\x1f\x7fb', 'ab'),
    ('a\u0085b'.encode(), 'ab'),
    ('a\u200bb\u2028c\u2029d\ufeffe\U000e0041f'.encode(), 'abcdef'),
    (b'a\xffb', 'a�b'),
])
def test_text_rule(raw, expected):
    """SC-RD-6: bytes to the first NUL, UTF-8 with replacement, no control or bidi characters.

    Security review: zero-width, format (Cf) and line/paragraph separators (Zl, Zp) go too.
    """
    assert text_from_bytes(raw) == expected


@pytest.mark.parametrize('limit', [NAME_CHARS, PATH_CHARS])
def test_text_is_capped(limit):
    """SC-RD-6, SC-RD-7: names at most 258 characters, paths at most 1024."""
    assert len(text_from_bytes(b'x' * 2000, limit)) == limit


def test_a_scene_name_and_a_path_are_cleaned(tmp_path):
    """SC-RD-6, SC-RD-7: a bidi override in a scene name and an image path is removed."""
    blend = BlendFile.load('s50c.blend')
    blend.set(blend.scene('Scene'), 'id.name', 'SCEvil‮gnp.exe'.encode())
    assert read_blend_file(blend.write(tmp_path / 'scene.blend')).values['scene_name'] == 'Evilgnp.exe'
    data = struct_bytes(blend.dna, 'Image', {'name': '//tex/‮a\x07.png'.encode()})
    block = Block(b'IM\0\0', blend.dna.index['Image'], 1, len(data), 1, data)
    known = Pointers(Accessor(blend.dna), SimpleNamespace(externals=[block], packed={}))
    assert external_path(Accessor(blend.dna), block, known).path == '//tex/a.png'
