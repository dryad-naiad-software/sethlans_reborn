# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Test helper for the scene reader (Blender scenes SC-RD-4 to SC-RD-7):
split a plain chunk 0 fixture into its blocks, change them, and write the
file again; build struct bytes from the file's own DNA.
"""
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import List

from shared.blend_reader.sdna import Dna, parse_dna

ASSETS = Path(__file__).resolve().parents[2] / 'assets'
SCENES = ASSETS / 'scenes'

_LEGACY_HEAD = struct.Struct('<4siQii')   # code, len, old, SDNAnr, nr
_LARGE_HEAD = struct.Struct('<4siQqq')    # code, SDNAnr, old, len, nr
_SCALAR = {'char': '<B', 'uchar': '<B', 'short': '<h', 'int': '<i', 'float': '<f'}


@dataclass
class RawBlock:
    code: bytes
    sdna: int
    old: int
    length: int
    count: int
    body: bytearray


class BlendFile:
    """A plain 8-byte-pointer ``.blend`` (``s45.blend`` or ``s50c.blend``) as blocks."""

    def __init__(self, raw: bytes):
        self.large = raw.startswith(b'BLENDER17')
        self.head = raw[:17 if self.large else 12]
        self.blocks: List[RawBlock] = []
        pos, bhead = len(self.head), self._bhead()
        while True:
            fields = bhead.unpack_from(raw, pos)
            if self.large:
                code, sdna, old, length, count = fields
            else:
                code, length, old, sdna, count = fields
            pos += bhead.size
            if code == b'ENDB':
                break
            self.blocks.append(RawBlock(code, sdna, old, length, count, bytearray(raw[pos:pos + length])))
            pos += length
        self.dna: Dna = parse_dna(bytes(self.find(b'DNA1')[0].body), 8)

    @classmethod
    def load(cls, name: str) -> 'BlendFile':
        return cls((SCENES / name).read_bytes())

    def _bhead(self) -> struct.Struct:
        return _LARGE_HEAD if self.large else _LEGACY_HEAD

    def _pack(self, block: RawBlock) -> bytes:
        if self.large:
            return _LARGE_HEAD.pack(block.code, block.sdna, block.old, block.length, block.count)
        return _LEGACY_HEAD.pack(block.code, block.length, block.old, block.sdna, block.count)

    def to_bytes(self) -> bytes:
        parts = [self.head]
        for block in self.blocks:
            parts += [self._pack(block), bytes(block.body)]
        parts.append(self._pack(RawBlock(b'ENDB', 0, 0, 0, 0, bytearray())))
        return b''.join(parts)

    def write(self, path: Path) -> Path:
        path.write_bytes(self.to_bytes())
        return path

    def find(self, code: bytes) -> List[RawBlock]:
        return [block for block in self.blocks if block.code == code]

    def struct_of(self, block: RawBlock) -> str:
        return self.dna.structs[block.sdna].name

    def get(self, block: RawBlock, path: str):
        field = self.dna.field(self.struct_of(block), path)
        if field.is_pointer:
            return struct.unpack_from('<Q', block.body, field.offset)[0]
        return struct.unpack_from(_SCALAR[field.type_name], block.body, field.offset)[0]

    def set(self, block: RawBlock, path: str, value) -> None:
        set_field(self.dna, self.struct_of(block), block.body, path, value)

    def scene(self, name: str) -> RawBlock:
        """The ``SC`` block whose ``id.name`` is ``'SC' + name``."""
        wanted = b'SC' + name.encode()
        for block in self.find(b'SC\0\0'):
            field = self.dna.field('Scene', 'id.name')
            raw = bytes(block.body[field.offset:field.offset + field.size])
            if raw.split(b'\0', 1)[0] == wanted:
                return block
        raise KeyError(name)

    def by_old(self, old: int) -> RawBlock:
        return next(block for block in self.blocks if block.old == old)


def set_field(dna: Dna, struct_name: str, body: bytearray, path: str, value) -> None:
    """Write ``value`` into the field at ``path`` of a ``struct_name`` held in ``body``."""
    field = dna.field(struct_name, path)
    if field.is_pointer:
        struct.pack_into('<Q', body, field.offset, value)
    elif isinstance(value, bytes):
        body[field.offset:field.offset + field.size] = value[:field.size].ljust(field.size, b'\0')
    else:
        struct.pack_into(_SCALAR[field.type_name], body, field.offset, value)


def dna_bytes(names, types, sizes, structs) -> bytes:
    """A ``DNA1`` body: ``structs`` is ``[(type index, [(field type, field name index), ...]), ...]``."""
    def align(buf: bytearray) -> None:
        buf.extend(b'\0' * (-len(buf) % 4))

    out = bytearray(b'SDNANAME' + struct.pack('<i', len(names)))
    for name in names:
        out += name + b'\0'
    align(out)
    out += b'TYPE' + struct.pack('<i', len(types))
    for type_name in types:
        out += type_name + b'\0'
    align(out)
    out += b'TLEN' + struct.pack(f'<{len(sizes)}H', *sizes)
    align(out)
    out += b'STRC' + struct.pack('<i', len(structs))
    for type_index, fields in structs:
        out += struct.pack('<HH', type_index, len(fields))
        for field_type, field_name in fields:
            out += struct.pack('<HH', field_type, field_name)
    return bytes(out)


def struct_bytes(dna: Dna, struct_name: str, values: dict) -> bytes:
    """A zeroed ``struct_name`` with ``values`` (``{path: value}``) written in."""
    body = bytearray(dna.struct(struct_name).size)
    for path, value in values.items():
        set_field(dna, struct_name, body, path, value)
    return bytes(body)


def patch_dna(blend: BlendFile, old: bytes, new: bytes) -> None:
    """Rename one DNA name or type in ``blend``'s ``DNA1`` and parse the DNA again.

    The lengths may differ by a multiple of 4, so the sections stay aligned.
    """
    assert (len(new) - len(old)) % 4 == 0
    block = blend.find(b'DNA1')[0]
    at = bytes(block.body).index(b'\0' + old + b'\0') + 1
    block.body[at:at + len(old)] = new
    block.length = len(block.body)
    blend.dna = parse_dna(bytes(block.body), 8)


def set_type_length(blend: BlendFile, type_name: str, size: int) -> None:
    """Set the ``TLEN`` entry of ``type_name`` in ``blend``'s ``DNA1`` and parse the DNA again."""
    body = blend.find(b'DNA1')[0].body
    raw = bytes(body)
    offset = raw.index(b'TYPE')
    count = struct.unpack_from('<i', raw, offset + 4)[0]
    types = raw[offset + 8:].split(b'\0', count)[:count]
    tlen = raw.index(b'TLEN') + 4 + 2 * types.index(type_name.encode())
    struct.pack_into('<H', body, tlen, size)
    blend.dna = parse_dna(bytes(body), 8)


class StripFile:
    """``s45.blend`` with hand-built sequencer blocks in scene ``Scene``'s run, after its ``Editing``.

    The blocks are ``DATA`` blocks of the file's own ``Sequence``, ``Strip``
    and ``StripElem`` structs (SC-RD-11), as Blender writes them.
    """

    def __init__(self, blend: BlendFile = None):
        self.blend = blend or BlendFile.load('s45.blend')
        self.editing = self.blend.by_old(self.blend.get(self.blend.scene('Scene'), 'ed'))
        self._at = self.blend.blocks.index(self.editing) + 1
        self._old = 0x50_0000_0000

    def data(self, struct_name: str, values: dict = None, body: bytes = None, count: int = 1) -> RawBlock:
        """Insert a ``DATA`` block of ``struct_name`` after the blocks added before."""
        if body is None:
            body = struct_bytes(self.blend.dna, struct_name, values or {})
        self._old += 0x1000
        block = RawBlock(b'DATA', self.blend.dna.index[struct_name], self._old, len(body), count, bytearray(body))
        self.blend.blocks.insert(self._at, block)
        self._at += 1
        return block

    def elements(self, names, stride: int = None) -> RawBlock:
        """A ``StripElem`` array of ``names`` (bytes), ``stride`` bytes apart."""
        stride = stride or self.blend.dna.struct('StripElem').size
        offset = self.blend.dna.field('StripElem', 'name').offset
        body = bytearray(stride * len(names))
        for number, name in enumerate(names):
            start = number * stride + offset
            body[start:start + len(name)] = name
        return self.data('StripElem', body=bytes(body), count=len(names))

    def strip(self, kind: int, directory: bytes = None, names=(), elements: RawBlock = None) -> RawBlock:
        """A ``Sequence`` of ``kind``; with a ``directory``, its ``Strip`` data and elements."""
        values = {'type': kind}
        if directory is not None:
            if elements is None and names:
                elements = self.elements(names)
            data = self.data('Strip', {'dir': directory, 'stripdata': elements.old if elements else 0})
            values['strip'] = data.old
        return self.data('Sequence', values)

    def link(self, strips, owner: RawBlock = None) -> None:
        """Chain ``strips`` by ``next`` and make them the list of ``owner`` (a meta) or the ``Editing``."""
        for strip, after in zip(strips, strips[1:]):
            self.blend.set(strip, 'next', after.old)
        self.blend.set(owner or self.editing, 'seqbase.first', strips[0].old if strips else 0)
