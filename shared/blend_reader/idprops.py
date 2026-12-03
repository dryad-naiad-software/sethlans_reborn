# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
ID-property lookups in kept blocks (Blender scenes SC-RD-5, SC-RD-6).

A group (``IDProperty.type`` ``IDP_GROUP`` = 6) lists its children in
``data.group``; each child is its own ``IDProperty`` block, reached by its
old address. A pointer resolves only to a kept block. A walk stops at
``list_steps`` steps or at a pointer already seen, and its result is then
``None``. ``find`` tells an absent child (``ABSENT``) from one that cannot
be read (``None``), which the square-samples rule needs (SC-RD-6, D7).
"""
from typing import Dict, Optional

from shared.blend_reader.blocks import Block
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.text import text_from_bytes

IDP_INT = 1
IDP_GROUP = 6
_IDPROP = 'IDProperty'


ABSENT = object()  # the group was read in full and has no such child


class _Aborted(Exception):
    """A list walk hit its step cap, a cycle or an unreadable link."""


class IdProps:
    """Finds named children of ID-property groups."""

    def __init__(self, acc: Accessor, by_old: Dict[int, Block], list_steps: int):
        self._acc = acc
        self._by_old = by_old
        self._steps = list_steps

    def _block(self, pointer) -> Optional[Block]:
        if not pointer:
            return None
        block = self._by_old.get(pointer)
        if block is None or self._acc.dna.struct_name(block.sdna) != _IDPROP:
            return None
        return block

    def _get(self, block: Block, path: str):
        return self._acc.value(block.data, _IDPROP, path)

    def _children(self, group: Block):
        seen, pointer = set(), self._get(group, 'data.group.first')
        while pointer != 0:
            if pointer is None or pointer in seen or len(seen) >= self._steps:
                raise _Aborted()  # unreadable, a cycle or the step cap
            seen.add(pointer)
            child = self._block(pointer)
            if child is None:
                raise _Aborted()
            yield child
            pointer = self._get(child, 'next')

    def find(self, group: Optional[Block], name: str):
        """The child ``name`` of ``group`` (any type), ``ABSENT``, or ``None`` when unreadable."""
        if group is None or self._get(group, 'type') != IDP_GROUP:
            return None
        unreadable = False
        try:
            for child in self._children(group):
                raw = self._get(child, 'name')
                unreadable = unreadable or raw is None
                if raw is not None and text_from_bytes(raw) == name:
                    return child
        except _Aborted:
            return None
        return None if unreadable else ABSENT

    def kind(self, prop: Block) -> Optional[int]:
        """``IDProperty.type`` of ``prop``."""
        return self._get(prop, 'type')

    def child(self, group: Optional[Block], name: str, kind: int) -> Optional[Block]:
        """The child ``name`` of type ``kind`` in ``group``; ``None`` if absent or unreadable."""
        found = self.find(group, name)
        if found is None or found is ABSENT:
            return None
        return found if self.kind(found) == kind else None

    def root(self, pointer) -> Optional[Block]:
        """The group an ``ID.properties`` or ``ID.system_properties`` pointer names."""
        return self._block(pointer)

    def int_value(self, prop: Optional[Block]) -> Optional[int]:
        return None if prop is None else self._get(prop, 'data.val')
