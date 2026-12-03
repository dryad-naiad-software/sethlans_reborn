# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``DNA1`` parse stays bounded (Blender scenes SC-RD-5; security review
F1 and W2): caps on names, name length, arrays and field references, the
deadline on every struct, and each name parsed once.
"""
import itertools

import pytest

from shared.blend_reader import BlendReadError, ReaderLimits
from shared.blend_reader import sdna
from shared.blend_reader.limits import TIMEOUT_MESSAGE, Deadline
from shared.blend_reader.sdna import DAMAGED, Accessor, parse_dna
from tests.unit.shared._blend_builder import BlendFile, dna_bytes


@pytest.fixture(scope='module')
def real_dna() -> bytes:
    return bytes(BlendFile.load('s45.blend').find(b'DNA1')[0].body)


def _one_struct(name: bytes, refs: int = 1) -> bytes:
    return dna_bytes([name], [b'int', b'S'], [4, 4], [(1, [(0, 0)] * refs)])


@pytest.mark.parametrize('build, limits', [
    (lambda real: _one_struct(b'x' * 1025), {}),
    (lambda real: _one_struct(b'x[65536][65536]'), {}),
    (lambda real: real, {'dna_names': 1000}),
    (lambda real: real, {'dna_fields': 1000}),
], ids=['name too long', 'array over 2**31', 'too many names', 'too many field references'])
def test_a_dna_over_a_cap_is_damaged(real_dna, build, limits):
    """Security review F1: DNA1 caps bound the parse's time and memory (SC-RD-5)."""
    with pytest.raises(BlendReadError, match=DAMAGED):
        parse_dna(build(real_dna), 8, ReaderLimits(**limits))


def test_empty_structs_count_against_the_field_cap():
    """Security review F1/r2: a DNA1 of empty structs is bounded by dna_fields."""
    data = dna_bytes([b'a'], [b'int', b'S'], [4, 4], [(1, [])] * 11)
    parse_dna(data, 8, ReaderLimits(dna_fields=11))
    with pytest.raises(BlendReadError, match=DAMAGED):
        parse_dna(data, 8, ReaderLimits(dna_fields=10))


def test_each_name_is_parsed_once(monkeypatch):
    """Security review F1: a name referred to by many fields is parsed once, not once per field."""
    calls = []
    real = sdna.name_info
    monkeypatch.setattr(sdna, 'name_info', lambda *args: calls.append(args) or real(*args))
    parse_dna(_one_struct(b'x[1][1][1]', refs=5000), 8)
    assert len(calls) == 1


def test_the_parse_checks_the_deadline(real_dna):
    """Security review F1: the deadline is checked while DNA1 is parsed (injected clock)."""
    ticks = itertools.count(0, 50)
    with pytest.raises(BlendReadError, match=TIMEOUT_MESSAGE):
        parse_dna(real_dna, 8, ReaderLimits(), Deadline(120, clock=lambda: next(ticks)))


def test_a_pointer_too_small_for_its_size_reads_as_null():
    """Security review W2: a zero-size pointer array never reads the bytes after it."""
    dna = parse_dna(dna_bytes([b'a', b'*p[0]'], [b'int', b'S'], [4, 4], [(1, [(0, 0), (0, 1)])]), 8)
    assert Accessor(dna).value(bytes(range(16)), 'S', 'p') is None
