# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The file's own DNA (``DNA1``) and field access by DNA name (Blender scenes
SC-RD-4, SC-RD-5, SC-RD-7).

Field offsets come only from the file's ``DNA1``: names, types, type
lengths and structs, each section 4-byte aligned. A field is found by its
**DNA name** without pointer stars and array brackets (``name[1024]`` is
``name``); a dotted path walks embedded structs (``r.cfra``). The layout
decoding is adapted from BAT 1.23's ``blendfile.BlendFile.decode_structs``
and ``blendfile/dna.py`` (GPL-2.0-or-later, Blender Foundation), as the
format is defined by Blender's ``dna_genfile.cc``.

The parse is bounded (SC-RD-5): at most ``dna_names`` names and types,
names of at most ``dna_name_chars`` characters, an array product of at
most 2**31, at most ``dna_fields`` field references in all (a struct
counts as at least one, so empty structs are bounded too), and the
deadline checked on every struct. Each name is parsed once, however many
fields refer to it.

``Accessor.value`` reads a field from a kept block prefix. A field missing
from the DNA is ``None``; a field beyond the kept prefix, or too small for
its type, is ``None`` too and is recorded in ``misses``, never read out of
bounds. ``misses`` keeps its first ``MAX_MISSES`` entries and counts the
rest in ``misses_more``, so no read pattern grows it without bound
(SC-RD-11).
"""
import re
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Union

from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.limits import MAX_MISSES, NO_DEADLINE, Deadline, ReaderLimits

DAMAGED = "unreadable .blend: damaged DNA1"
_INT32 = struct.Struct('<i')
_SHORT2 = struct.Struct('<HH')  # unsigned: a negative index must not wrap round
_ARRAY = re.compile(r'\[(\d+)\]')
_MAX_ARRAY = 2 ** 31
_SCALARS = {
    'char': 'B', 'uchar': 'B', 'int8_t': 'b', 'uint8_t': 'B', 'bool': 'B',
    'short': 'h', 'ushort': 'H', 'int16_t': 'h', 'uint16_t': 'H',
    'int': 'i', 'uint': 'I', 'int32_t': 'i', 'uint32_t': 'I',
    'int64_t': 'q', 'uint64_t': 'Q', 'float': 'f', 'double': 'd',
}


@dataclass(frozen=True, slots=True)
class Field:
    name: str        # bare DNA name: no '*', '(', ')' or '[n]'
    type_name: str
    offset: int
    size: int
    count: int       # array elements (1 for a scalar)
    is_pointer: bool


@dataclass(frozen=True, slots=True)
class StructDef:
    name: str
    size: int
    fields: Dict[str, Field]  # first field of a bare name wins


def _bare(full: str) -> str:
    return full.strip('*()').split('[', 1)[0].strip('*()')


NameInfo = Tuple[str, int, bool]  # bare name, array elements, is a pointer


def name_info(full: str, max_chars: int) -> NameInfo:
    """The parsed DNA name; ``ValueError`` when it is too long or its array too large."""
    if len(full) > max_chars:
        raise ValueError("DNA name too long")
    count = 1
    for dim in _ARRAY.findall(full):
        count *= int(dim)
        if count > _MAX_ARRAY:
            raise ValueError("DNA array too large")
    return _bare(full), count, '*' in full


class Dna:
    """The structs of one file's ``DNA1``."""

    def __init__(self, structs: List[StructDef], pointer_size: int):
        self.structs = structs
        self.pointer_size = pointer_size
        self.index: Dict[str, int] = {}
        for number, item in enumerate(structs):
            self.index.setdefault(item.name, number)

    def struct(self, name: str) -> Optional[StructDef]:
        number = self.index.get(name)
        return None if number is None else self.structs[number]

    def struct_name(self, sdna: int) -> Optional[str]:
        return self.structs[sdna].name if 0 <= sdna < len(self.structs) else None

    def field(self, struct_name: str, path: str) -> Optional[Field]:
        """The field at dotted ``path`` in ``struct_name``, offset from the struct start."""
        current, offset, found = self.struct(struct_name), 0, None
        for part in path.split('.'):
            if current is None:
                return None
            found = current.fields.get(part)
            if found is None:
                return None
            offset += found.offset
            current = None if found.is_pointer else self.struct(found.type_name)
        return Field(found.name, found.type_name, offset, found.size, found.count, found.is_pointer)


def _strings(data: bytes, offset: int, count: int, limit: int):
    if not 0 <= count <= limit:
        raise ValueError("too many DNA strings")
    out = []
    for _ in range(count):
        end = data.index(b'\x00', offset)
        out.append(data[offset:end].decode('latin-1'))
        offset = end + 1
    return out, (offset + 3) & ~3


def _tag(data: bytes, offset: int, tag: bytes) -> int:
    if data[offset:offset + 4] != tag:
        raise ValueError(tag)
    return offset + 4


def _struct(data: bytes, offset: int, header, types, sizes, infos, pointer_size: int) -> StructDef:
    type_index, field_count = header
    fields: Dict[str, Field] = {}
    position = 0
    for index in range(field_count):
        field_type, field_name = _SHORT2.unpack_from(data, offset + 4 * index)
        bare, count, is_pointer = infos[field_name]
        size = (pointer_size if is_pointer else sizes[field_type]) * count
        fields.setdefault(bare, Field(bare, types[field_type], position, size, count, is_pointer))
        position += size
    return StructDef(types[type_index], sizes[type_index], fields)


def _parse(data: bytes, pointer_size: int, limits: ReaderLimits, deadline: Deadline) -> Dna:
    offset = _tag(data, _tag(data, 0, b'SDNA'), b'NAME')
    names, offset = _strings(data, offset + 4, _INT32.unpack_from(data, offset)[0], limits.dna_names)
    infos = [name_info(name, limits.dna_name_chars) for name in names]
    offset = _tag(data, offset, b'TYPE')
    types, offset = _strings(data, offset + 4, _INT32.unpack_from(data, offset)[0], limits.dna_names)
    offset = _tag(data, offset, b'TLEN')
    sizes = struct.unpack_from(f'<{len(types)}H', data, offset)
    offset = _tag(data, (offset + 2 * len(types) + 3) & ~3, b'STRC')
    structs: List[StructDef] = []
    count, total = _INT32.unpack_from(data, offset)[0], 0
    offset += 4
    for _ in range(count):
        deadline.check()
        header = _SHORT2.unpack_from(data, offset)
        total += max(header[1], 1)  # an empty struct still costs memory
        if total > limits.dna_fields:
            raise ValueError("too many DNA fields")
        structs.append(_struct(data, offset + 4, header, types, sizes, infos, pointer_size))
        offset += 4 + 4 * header[1]
    return Dna(structs, pointer_size)


def parse_dna(data: bytes, pointer_size: int, limits: ReaderLimits = ReaderLimits(),
              deadline: Deadline = NO_DEADLINE) -> Dna:
    """The ``Dna`` of a ``DNA1`` body; ``BlendReadError`` when damaged or over a cap."""
    try:
        return _parse(data, pointer_size, limits, deadline)
    except (struct.error, ValueError, IndexError) as exc:
        raise BlendReadError(DAMAGED) from exc


Value = Union[int, float, bytes, None]


class Accessor:
    """Reads DNA fields from kept prefixes; records reads past a prefix."""

    def __init__(self, dna: Dna):
        self.dna = dna
        self.misses: List[str] = []
        self.misses_more = 0
        self._pointer = struct.Struct('<I' if dna.pointer_size == 4 else '<Q')

    def _miss(self, name: str) -> None:
        if len(self.misses) < MAX_MISSES:
            self.misses.append(name)
        else:
            self.misses_more += 1

    def value(self, data: Optional[bytes], struct_name: Optional[str], path: str, base: int = 0) -> Value:
        """A pointer or number, or the raw bytes of a ``char`` array; else ``None``."""
        if data is None or struct_name is None:
            return None
        field = self.dna.field(struct_name, path)
        if field is None:
            return None
        start = base + field.offset
        if start < 0 or start + field.size > len(data):
            self._miss(f'{struct_name}.{path}')
            return None
        if field.is_pointer:
            if field.size < self._pointer.size:
                return None
            return self._pointer.unpack_from(data, start)[0]
        if field.type_name == 'char' and field.count > 1:
            return data[start:start + field.size]
        code = _SCALARS.get(field.type_name)
        if code is None or struct.calcsize('<' + code) > field.size:
            return None
        return struct.unpack_from('<' + code, data, start)[0]
