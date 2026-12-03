# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The files of the sequencer's strips (Blender scenes SC-RD-11, D8).

Every kept scene's sequencer is walked, as SC-RD-7 checks every image
block, used or not. Names come from the file's own DNA (Blender renamed
the structs in code only): ``Scene.ed`` is an ``Editing`` whose
``seqbase`` lists the strips; a strip is a ``Sequence`` (``next``,
``type``, ``strip``, ``seqbase``); its data is a ``Strip`` (``dir`` and
``stripdata``); each element is a ``StripElem`` (``name``). A name
missing from the DNA, a field of another kind, or a ``StripElem`` stride
outside ``name``'s end to ``STRIP_STRIDE_MAX`` means the file's strips
cannot be read: one ``unchecked`` per scene with strips.

Kinds by ``type``: image (0) gives each element read, ``dir`` joined with
its name; movie (3) gives ``dir`` and its first element; meta (1) is
walked one level deeper. Sound strips play their ``bSound`` (an ``SO``
block, checked by SC-RD-7); scene, clip, mask and effect strips have no
file of their own. An image strip of one numbered sequence (at least two
elements read, one SC-RD-7 sequence key) is one ``ELEMENTS`` path whose
elements are each looked up exactly; elements past the read count are
taken as covered by it. Any other image strip gives each element as its
own path and counts its shortfall.

Bounds: ``max_strips`` strips per file, ``strip_elements`` names per
strip, ``strip_element_reads`` element reads per file, ``meta_depth``
nested metas, the list step cap and the already-seen stop; each
``StripElem`` block is read at most once per file, and no read passes the
kept prefix. ``dir`` is cleaned once per element block and each name once;
a folder already over 1,024 characters decodes no name. Duplicate paths
are removed (``external.path_key``). Every shortfall counts as
``unchecked``, never in silence; the deadline is checked on every strip
and every meta entered.
"""
from dataclasses import dataclass, field
from typing import List, Optional, Set, Tuple

from shared.blend_reader.blocks import EDITING, STRIP, STRIP_DATA, STRIP_ELEM, Block, Pass
from shared.blend_reader.external import ELEMENTS, EXACT, ExternalPath, path_key
from shared.blend_reader.limits import STRIP_STRIDE_MAX, Deadline, ReaderLimits
from shared.blend_reader.resolve import sequence_key
from shared.blend_reader.sdna import Accessor, Dna
from shared.blend_reader.text import PATH_CHARS, text_from_bytes

TYPE_IMAGE, TYPE_META, TYPE_MOVIE = 0, 1, 3
_INT_TYPES = frozenset({'int', 'int32_t', 'short', 'int16_t'})
_POINTERS = ((EDITING, 'seqbase.first'), (STRIP, 'next'), (STRIP, 'strip'), (STRIP, 'seqbase.first'),
             (STRIP_DATA, 'stripdata'))
_TEXTS = ((STRIP_DATA, 'dir'), (STRIP_ELEM, 'name'))


@dataclass(frozen=True)
class _Layout:
    stride: int
    name_offset: int
    name_size: int


@dataclass
class StripRead:
    paths: List[ExternalPath] = field(default_factory=list)
    unchecked: int = 0


class _Stopped(Exception):
    """The walk reached ``max_strips``."""


def strip_layout(dna: Dna) -> Optional[_Layout]:
    """The ``StripElem`` layout; ``None`` when the strips cannot be read (module doc)."""
    if any(not getattr(dna.field(*spec), 'is_pointer', False) for spec in _POINTERS):
        return None
    kind = dna.field(STRIP, 'type')
    if kind is None or kind.is_pointer or kind.type_name not in _INT_TYPES:
        return None
    for spec in _TEXTS:  # one-byte chars only: a char of another DNA size is no text (S1)
        text = dna.field(*spec)
        if (text is None or text.is_pointer or text.type_name != 'char' or text.count < 2
                or text.size != text.count):
            return None
    name, stride = dna.field(STRIP_ELEM, 'name'), dna.struct(STRIP_ELEM).size
    if not name.offset + name.size <= stride <= STRIP_STRIDE_MAX:
        return None
    return _Layout(stride, name.offset, name.size)


def folder_text(raw_dir: bytes) -> str:
    """``dir`` cleaned by the text rule (cut at its own NUL), with one ``/`` added when needed (F4)."""
    folder = text_from_bytes(raw_dir, len(raw_dir))
    if folder and not folder.endswith(('/', '\\')):
        folder += '/'
    return folder


class _Walk:
    def __init__(self, result: Pass, acc: Accessor, limits: ReaderLimits, deadline: Deadline):
        self.result, self.acc, self.limits, self.deadline = result, acc, limits, deadline
        self.layout = strip_layout(acc.dna)
        self.out = StripRead()
        self.strips = self.reads = 0
        self.read_blocks: Set[int] = set()
        self.keys: Set[tuple] = set()

    def _kept(self, pointer, struct_name: str) -> Optional[Block]:
        block = self.result.by_old.get(pointer) if pointer else None
        if block is None or self.acc.dna.struct_name(block.sdna) != struct_name:
            return None
        return block

    def _get(self, block: Block, struct_name: str, path: str):
        return self.acc.value(block.data, struct_name, path)

    def run(self) -> StripRead:
        self.out.unchecked += self.result.scene_count - len(self.result.scenes)  # unknown whether they have strips
        try:
            for scene in self.result.scenes:
                self._scene(scene)
        except _Stopped:
            self.out.unchecked += 1
        return self.out

    def _scene(self, scene: Block) -> None:
        struct_name = self.acc.dna.struct_name(scene.sdna)
        if struct_name is None or self.acc.dna.field(struct_name, 'ed') is None:
            # A DNA with a sequencer but no Scene.ed hides the strips: count it (security N1)
            self.out.unchecked += 1 if EDITING in self.acc.dna.index else 0
            return
        pointer = self._get(scene, struct_name, 'ed')
        if pointer == 0:
            return
        editing = self._kept(pointer, EDITING)
        first = None if editing is None else self._get(editing, EDITING, 'seqbase.first')
        if first == 0:
            return
        if first is None or self.layout is None:
            self.out.unchecked += 1
            return
        self._list(first, 0)

    def _list(self, pointer, depth: int) -> None:
        seen = set()
        while pointer != 0:
            self.deadline.check()
            block = None if pointer in seen or len(seen) >= self.limits.list_steps else self._kept(pointer, STRIP)
            if block is None:  # unreadable, damaged, a cycle or the step cap
                self.out.unchecked += 1
                return
            if self.strips >= self.limits.max_strips:
                raise _Stopped()
            seen.add(pointer)
            self.strips += 1
            self._strip(block, depth)
            pointer = self._get(block, STRIP, 'next')

    def _strip(self, block: Block, depth: int) -> None:
        kind = self._get(block, STRIP, 'type')
        if kind is None:  # a block shorter than its struct
            self.out.unchecked += 1
        elif kind == TYPE_META:
            first = self._get(block, STRIP, 'seqbase.first')
            if first == 0:
                return
            if depth >= self.limits.meta_depth:
                self.out.unchecked += 1
                return
            self._list(first, depth + 1)
        elif kind in (TYPE_IMAGE, TYPE_MOVIE):
            self._media(block, kind)

    def _media(self, block: Block, kind: int) -> None:
        pointer = self._get(block, STRIP, 'strip')
        if pointer == 0:
            return
        data = self._kept(pointer, STRIP_DATA)
        elements = None if data is None else self._get(data, STRIP_DATA, 'stripdata')
        if elements == 0:
            return
        elements = self._kept(elements, STRIP_ELEM)
        raw_dir = None if data is None else self._get(data, STRIP_DATA, 'dir')
        if elements is None or not isinstance(raw_dir, bytes):
            self.out.unchecked += 1
            return
        if elements.old in self.read_blocks:
            return  # read once per file (F1)
        self.read_blocks.add(elements.old)
        folder = folder_text(raw_dir)  # cleaned once per element block, never per element (S2)
        if len(folder) > PATH_CHARS:  # every path would be longer: no name is decoded
            readable = self._readable(elements)
            self.out.unchecked += min(readable, 1) if kind == TYPE_MOVIE else readable
        elif kind == TYPE_MOVIE:
            self._movie(folder, elements)
        else:
            self._image(folder, elements)

    def _readable(self, elements: Block) -> int:
        """Elements the block really holds: ``min(max(nr, 0), length // stride)`` (F3)."""
        return min(max(elements.count, 0), elements.length // self.layout.stride)

    def _names(self, elements: Block, limit: int) -> Tuple[List[str], int]:
        """The names read from ``elements``, each cleaned once, and its readable count (F3)."""
        stride, offset, size = self.layout.stride, self.layout.name_offset, self.layout.name_size
        readable = self._readable(elements)
        kept = len(elements.data) // stride
        read = max(min(readable, kept, limit, self.limits.strip_element_reads - self.reads), 0)
        self.reads += read
        data = elements.data
        return [text_from_bytes(data[i * stride + offset:i * stride + offset + size], size)
                for i in range(read)], readable

    def _add(self, item: ExternalPath) -> None:
        key = path_key(item)
        if key not in self.keys:
            self.keys.add(key)
            self.out.paths.append(item)

    def _paths(self, folder: str, names: List[str]) -> List[str]:
        """The joined paths; one over ``PATH_CHARS`` is counted, never cut (F4)."""
        joined = [folder + name for name in names]
        kept = [path for path in joined if len(path) <= PATH_CHARS]
        self.out.unchecked += len(joined) - len(kept)
        return kept

    def _movie(self, folder: str, elements: Block) -> None:
        names, readable = self._names(elements, 1)
        if not names:
            self.out.unchecked += 1 if readable else 0
            return
        for path in self._paths(folder, names):
            self._add(ExternalPath(path, 'movie', EXACT))

    def _image(self, folder: str, elements: Block) -> None:
        names, readable = self._names(elements, self.limits.strip_elements)
        if not names:
            self.out.unchecked += 1 if readable else 0
            return
        paths = self._paths(folder, names)
        keys = {sequence_key(name) for name in names}
        if len(paths) == len(names) >= 2 and len(keys) == 1 and None not in keys:
            self._add(ExternalPath(paths[0], 'image', ELEMENTS, tuple(paths)))
            return
        self.out.unchecked += readable - len(names)
        for path in paths:
            self._add(ExternalPath(path, 'image', EXACT))


def strip_paths(result: Pass, acc: Accessor, limits: ReaderLimits, deadline: Deadline) -> StripRead:
    """The sequencer strips' external paths and their ``unchecked`` count (SC-RD-11)."""
    return _Walk(result, acc, limits, deadline).run()
