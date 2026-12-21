# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The external file paths a ``.blend`` names (Blender scenes SC-RD-7).

The path field is looked up by its **DNA name** in the file's own
``DNA1``: ``name`` in ``Image``, ``Library``, ``bSound``, ``VFont`` and
``MovieClip`` (``filepath`` in Blender's code only) and ``filepath`` in
``CacheFile`` and ``Volume``. The struct's own field is meant, never
``id.name``.

Skipped: an ID with ``id.lib`` set (linked from a library); an image whose
``source`` is generated (4) or viewer (5); a font at ``<builtin>``; an
empty path; anything packed (``Image.packedfiles.first``, ``packedfile`` of
a sound, volume, font or library, or a 5.0 archive library's
``archive_parent_library``). Sequences (image source 2, movie clip source
1) and tiles (image source 6, or a ``<UDIM>`` / ``<UVTILE>`` token) are
marked for pattern matching. A volume or cache with ``is_sequence`` is
marked ``FRAME``: Blender opens another frame only when digits end right
at the extension (``BLI_path_frame_get``), else the stored file.
Sequencer strips add their own paths (``strips``); a strip of one
numbered sequence is one ``ELEMENTS`` path that lists each element read.
"""
from dataclasses import dataclass
from typing import List, Optional, Tuple

from shared.blend_reader.blocks import Block
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.text import PATH_CHARS, text_from_bytes

EXACT, SEQUENCE, TILES, FRAME, ELEMENTS = 'exact', 'sequence', 'tiles', 'frame', 'elements'
TILE_TOKENS = ('<UDIM>', '<UVTILE>')
BUILTIN_FONT = '<builtin>'
IMA_SRC_SEQUENCE, IMA_SRC_GENERATED, IMA_SRC_VIEWER, IMA_SRC_TILED = 2, 4, 5, 6
MCLIP_SRC_SEQUENCE = 1

# block code -> (kind, DNA name of the path field)
PATH_FIELDS = {
    b'IM\0\0': ('image', 'name'),
    b'LI\0\0': ('library', 'name'),
    b'SO\0\0': ('sound', 'name'),
    b'VF\0\0': ('font', 'name'),
    b'MC\0\0': ('movie', 'name'),
    b'CF\0\0': ('cache', 'filepath'),
    b'VO\0\0': ('volume', 'filepath'),
}
LIBRARY = b'LI\0\0'
PACKED_LIBRARY_NAME = '(packed library)'
PACKED_LIBRARY_REASON = ("a packed or archived library cannot be checked; unpack it, or link it from a file "
                         "inside the scene's folder")
_PACKED = {
    b'IM\0\0': ('packedfiles.first',),
    b'SO\0\0': ('packedfile',),
    b'VO\0\0': ('packedfile',),
    b'VF\0\0': ('packedfile',),
}


@dataclass(frozen=True)
class ExternalPath:
    path: str
    kind: str
    match: str = EXACT  # EXACT, SEQUENCE, TILES, FRAME or ELEMENTS
    elements: Tuple[str, ...] = ()  # ELEMENTS: every path read, each looked up exactly
    packed: bool = False  # a packed or archived library: Blender opens what it holds at load, so it is never safe


def path_key(item: ExternalPath) -> tuple:
    """Two paths with one key are the same external file: an ``ELEMENTS`` strip by its
    first and last element, count and kind; any other path by (path, kind, match)."""
    if item.match == ELEMENTS:
        return (item.elements[0], item.elements[-1], len(item.elements), item.kind)
    return (item.path, item.kind, item.match)


def unique(paths: List[ExternalPath]) -> List[ExternalPath]:
    """``paths`` without duplicates (``path_key``), in order."""
    seen, out = set(), []
    for item in paths:
        key = path_key(item)
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _match(code: bytes, get, path: str) -> str:
    if code == b'IM\0\0':
        source = get('source')
        if source == IMA_SRC_TILED or any(token in path for token in TILE_TOKENS):
            return TILES
        return SEQUENCE if source == IMA_SRC_SEQUENCE else EXACT
    if code == b'MC\0\0':
        return SEQUENCE if get('source') == MCLIP_SRC_SEQUENCE else EXACT
    if code in (b'VO\0\0', b'CF\0\0'):
        return FRAME if get('is_sequence') else EXACT
    return EXACT


class Pointers:
    """Which stored addresses point at a real kept block (Blender reads an unknown address as NULL).

    A pointer counts as packed data only when it resolves to a ``PackedFile``/``ImagePackedFile`` block
    that follows the same ID, and ``id.lib`` of a non-Library block as a library link only when it
    resolves to a kept library block; otherwise the path is judged like any other. A Library block's own
    ``packedfile``, ``archive_parent_library`` and ``id.lib`` are handled in ``external_path``: never safe.
    """

    def __init__(self, acc: Accessor, result):
        self._acc, self._result = acc, result
        self._libraries = {b.old for b in result.externals if b.code == b'LI\0\0'}

    def packed(self, owner: int, address: int) -> bool:
        """``address`` is a packed-file block that follows the ID at ``owner`` (Blender looks nowhere else)."""
        sdna = self._result.packed.get((owner, address))
        return sdna is not None and self._acc.dna.struct_name(sdna) in ('PackedFile', 'ImagePackedFile')

    def library(self, address: int) -> bool:
        return address in self._libraries


def _skipped(code: bytes, get, path: str, known: Pointers, owner: int) -> bool:
    if not path or (get('id.lib') and known.library(get('id.lib'))):
        return True
    for name in _PACKED.get(code, ()):
        value = get(name)
        if value and known.packed(owner, value):
            return True
    if code == b'IM\0\0' and get('source') in (IMA_SRC_GENERATED, IMA_SRC_VIEWER):
        return True
    return code == b'VF\0\0' and path == BUILTIN_FONT


def external_path(acc: Accessor, block: Block, known: Pointers) -> Optional[ExternalPath]:
    """The external path of one kept ``IM``/``LI``/``SO``/``VF``/``MC``/``CF``/``VO`` block, or ``None``."""
    spec = PATH_FIELDS.get(block.code)
    if spec is None:
        return None
    kind, field_name = spec
    struct_name = acc.dna.struct_name(block.sdna)

    def get(path: str):
        return acc.value(block.data, struct_name, path)

    raw = get(field_name)
    path = '' if not isinstance(raw, bytes) else text_from_bytes(raw, PATH_CHARS)
    if block.code == LIBRARY and (get('packedfile') or get('archive_parent_library') or get('id.lib')):
        # packed, archived or (never honest) linked by ``id.lib``, resolved or not: its own libraries are
        # opened from disk at load, and a dangling data pointer makes Blender open ``path`` instead
        # (UR-SC-3, UR-SC-4)
        return ExternalPath(path=path or PACKED_LIBRARY_NAME, kind=kind, packed=True)
    if _skipped(block.code, get, path, known, block.old):
        return None
    return ExternalPath(path=path, kind=kind, match=_match(block.code, get, path))


def collect(acc: Accessor, result) -> List[ExternalPath]:
    """Every external path of the kept external blocks of ``result``, in file order (SC-RD-7)."""
    known = Pointers(acc, result)
    found = (external_path(acc, block, known) for block in result.externals)
    return [item for item in found if item is not None]
