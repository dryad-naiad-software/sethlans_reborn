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
