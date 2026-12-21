# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One forward pass over the blocks of a ``.blend`` (Blender scenes SC-RD-4,
SC-RD-5).

Kept, as raw prefixes (decoded once ``DNA1``, written last, has arrived):

* ``DNA1`` whole (at most ``dna_bytes``, else unreadable);
* ``GLOB`` (``glob_bytes``);
* every ``SC`` block (``scene_bytes``; at most ``max_scenes`` kept, all
  counted);
* the run of ``DATA`` blocks right after an ``SC`` block (``data_bytes``
  each, ``run_bytes`` per run, ``runs_total`` for all runs). The run ends
  at the first block that is not ``DATA``. ``ToolSettings``' struct index
  is known only once ``DNA1`` is read, so ``Pass.finish`` then cuts the run
  at the first ``ToolSettings``; of the tail it keeps only the ``Editing``
  struct (the scene's sequencer, SC-RD-8's camera rule) and the strip
  structs ``Sequence``, ``Strip`` and ``StripElem`` (SC-RD-11). They were
  charged to the run's pot during the pass, so keeping them adds no pot
  and raises no peak;
* the first ``object_bytes`` of every ``OB`` block;
* the first ``external_bytes`` of every ``IM``, ``LI``, ``SO``, ``MC``,
  ``VO``, ``VF`` and ``CF`` block.

Every other body is skipped. A run's ``DATA`` blocks count against the
runs' pot; every other prefix against ``kept_total``. Each kept block costs
its prefix plus ``block_overhead`` bytes. A prefix past its pot is dropped
and counted by block code in ``Pass.dropped``, so the reply can say that
part of the scene was not checked. "Unreadable .blend" when there are more
than ``max_blocks`` blocks, a block is longer than the rest of the input,
or there is no ``DNA1``. The deadline is checked on every block.
"""
from collections import Counter
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from shared.blend_reader.errors import BlendReadError
from shared.blend_reader.header import LARGE_PREFIX, LARGE_SIZE, LEGACY_SIZE, FileHeader, parse_header
from shared.blend_reader.limits import Deadline, ReaderLimits
from shared.blend_reader.sdna import Dna, parse_dna
from shared.blend_reader.source import Source

MAX_PACKED = 100_000  # packed-file blocks noted; past it a pointer is unresolved (the safe side)
PACKED_OWNERS = (b'IM\0\0', b'SO\0\0', b'VO\0\0', b'VF\0\0')  # IDs whose packed files follow them
EXTERNAL_CODES = (b'IM\0\0', b'LI\0\0', b'SO\0\0', b'MC\0\0', b'VO\0\0', b'VF\0\0', b'CF\0\0')
SCENE = b'SC\0\0'
OBJECT = b'OB\0\0'
DATA = b'DATA'
GLOB = b'GLOB'
DNA1 = b'DNA1'
ENDB = b'ENDB'
TOOL_SETTINGS = 'ToolSettings'
EDITING = 'Editing'
STRIP = 'Sequence'         # a sequencer strip (``Strip`` in Blender's code)
STRIP_DATA = 'Strip'       # its data (``StripData`` in Blender's code)
STRIP_ELEM = 'StripElem'   # one element (file name) of the data
TAIL_STRUCTS = (EDITING, STRIP, STRIP_DATA, STRIP_ELEM)


@dataclass
class Block:
    code: bytes
    sdna: int
    old: int
    length: int
    count: int
    data: bytes  # the kept prefix


@dataclass
class Pass:
    header: FileHeader
    dna: Optional[Dna] = None
    glob: Optional[Block] = None
    scenes: List[Block] = field(default_factory=list)
    scene_count: int = 0
    runs: List[List[Block]] = field(default_factory=list)  # the DATA run after each kept SC block
    tail: List[Block] = field(default_factory=list)  # Editing and strip structs from the runs' tails
    objects: List[Block] = field(default_factory=list)
    externals: List[Block] = field(default_factory=list)
    by_old: Dict[int, Block] = field(default_factory=dict)
    packed: Dict[tuple, int] = field(default_factory=dict)  # (owning ID's address, DATA address) -> sdna
    dropped: Counter = field(default_factory=Counter)  # block code -> prefixes dropped past a pot
    run_drops: List[bool] = field(default_factory=list)  # a DATA block of that run was dropped
    incomplete: List[bool] = field(default_factory=list)  # dropped before ToolSettings was kept

    def run_incomplete(self, scene: Block) -> bool:
        """``True`` when the scene's ID-property run may have lost blocks to a pot."""
        index = next((i for i, kept in enumerate(self.scenes) if kept is scene), None)
        return index is not None and self.incomplete[index]

    def finish(self) -> None:
        """Cut each run at ``ToolSettings`` and index kept blocks by old address."""
        tool = self.dna.index.get(TOOL_SETTINGS)
        tail = {self.dna.index[name] for name in TAIL_STRUCTS if name in self.dna.index}
        for run, drops in zip(self.runs, self.run_drops):
            cut = next((i for i, block in enumerate(run) if block.sdna == tool), None)
            self.incomplete.append(drops and cut is None)
            cut = len(run) if cut is None else cut
            self.tail += [block for block in run[cut:] if block.sdna in tail]
            del run[cut:]
        kept = [*self.scenes, *self.objects, *self.externals, *self.tail]
        kept += [block for run in self.runs for block in run]
        for block in kept:
            self.by_old.setdefault(block.old, block)


class _Walker:
    def __init__(self, source: Source, limits: ReaderLimits, deadline: Deadline):
        self.source, self.limits, self.deadline = source, limits, deadline
        self.kept = 0        # every prefix but the runs'
        self.runs_kept = 0   # all runs
        self.run_kept = 0    # the current run
        self.run: Optional[List[Block]] = None
        self.owner: Optional[int] = None  # address of the IM/SO/VO/VF block the DATA blocks now follow

    def _cap(self, code: bytes, result: Pass) -> int:
        """Bytes to keep of a block with ``code``; 0 to skip it."""
        limits = self.limits
        if code == SCENE:
            return limits.scene_bytes if result.scene_count <= limits.max_scenes else 0
        if code == DATA:
            return limits.data_bytes if self.run is not None else 0
        if code == GLOB:
            return limits.glob_bytes
        if code == OBJECT:
            return limits.object_bytes
        if code in EXTERNAL_CODES:
            return limits.external_bytes
        return 0

    def _charge(self, code: bytes, keep: int) -> bool:
        """Charge a kept prefix to its pot; ``False`` when it does not fit."""
        cost = keep + self.limits.block_overhead
        if code == DATA:
            if (self.run_kept + cost > self.limits.run_bytes
                    or self.runs_kept + cost > self.limits.runs_total):
                return False
            self.run_kept += cost
            self.runs_kept += cost
            return True
        if self.kept + cost > self.limits.kept_total:
            return False
        self.kept += cost
        return True

    def _body(self, length: int, keep: int) -> bytes:
        data = self.source.read(keep) if keep else b''
        if len(data) < keep or self.source.skip(length - keep) < length - keep:
            raise BlendReadError("unreadable .blend: a block is longer than the rest of the input")
        return data

    def _store(self, block: Block, result: Pass) -> None:
        code = block.code
        if code == SCENE:
            result.scenes.append(block)
            self.run, self.run_kept = [], 0
            result.runs.append(self.run)
            result.run_drops.append(False)
            return
        if code == DATA:
            self.run.append(block)
            return
        self.run = None
        if code == GLOB:
            result.glob = block
        elif code == OBJECT:
            result.objects.append(block)
        else:
            result.externals.append(block)

    def _dna(self, length: int, result: Pass) -> None:
        if length > self.limits.dna_bytes:
            raise BlendReadError("unreadable .blend: DNA1 is too large")
        body = self._body(length, length)
        result.dna = parse_dna(body, result.header.pointer_size, self.limits, self.deadline)
        self.run = None

    def _note_owner(self, code: bytes, old: int) -> None:
        if code != DATA:
            self.owner = old if code in PACKED_OWNERS else None

    def _note_packed(self, code: bytes, old: int, sdna: int, result: Pass) -> None:
        if code == DATA and self.owner is not None and len(result.packed) < MAX_PACKED:
            result.packed.setdefault((self.owner, old), sdna)

    def block(self, raw: bytes, result: Pass) -> bool:
        """Handle one block; ``False`` at ``ENDB``."""
        code, sdna, old, length, count = result.header.unpack_bhead(raw)
        if code == ENDB:
            return False
        if length < 0:
            raise BlendReadError("unreadable .blend: negative block length")
        self._note_owner(code, old)
        if code == SCENE:
            result.scene_count += 1
        if code == DNA1:
            self._dna(length, result)
            return True
        keep = min(self._cap(code, result), length)
        if keep and not self._charge(code, keep):
            result.dropped[code] += 1
            if code == DATA:
                result.run_drops[-1] = True
            keep = 0
        self._note_packed(code, old, sdna, result)
        data = self._body(length, keep)
        if keep:
            self._store(Block(code, sdna, old, length, count, data), result)
        elif code != DATA:
            self.run = None
        return True


def read_blocks(source: Source, limits: ReaderLimits, deadline: Deadline) -> Pass:
    """The kept blocks of the ``.blend`` in ``source`` (one forward pass)."""
    raw = source.read(LEGACY_SIZE)
    if raw.startswith(LARGE_PREFIX):
        raw += source.read(LARGE_SIZE - LEGACY_SIZE)
    header = parse_header(raw)
    result = Pass(header=header)
    walker = _Walker(source, limits, deadline)
    size, blocks = header.bhead.size, 0
    while True:
        deadline.check()
        raw = source.read(size)
        if not raw:
            break
        if len(raw) < size:
            raise BlendReadError("unreadable .blend: truncated block header")
        blocks += 1
        if blocks > limits.max_blocks:
            raise BlendReadError(f"unreadable .blend: more than {limits.max_blocks} blocks")
        if not walker.block(raw, result):
            break
    if result.dna is None:
        raise BlendReadError("unreadable .blend: no DNA1")
    result.finish()
    return result
