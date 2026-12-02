# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
ID-property lookups in kept blocks (Blender scenes SC-RD-5, SC-RD-6).

A group (``IDProperty.type`` ``IDP_GROUP`` = 6) lists its children in
``data.group``; each child is its own ``IDProperty`` block, reached by its
old address. A pointer resolves only to a kept block. A walk stops at
``list_steps`` steps or at a pointer already seen, and its result is then
``None``.
"""
from typing import Dict, Optional

from shared.blend_reader.blocks import Block
from shared.blend_reader.sdna import Accessor
from shared.blend_reader.text import text_from_bytes

IDP_INT = 1
IDP_GROUP = 6
_IDPROP = 'IDProperty'


class _Aborted(Exception):
    """A list walk hit its step cap or a cycle."""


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
        while pointer:
            if pointer in seen or len(seen) >= self._steps:
                raise _Aborted()
            seen.add(pointer)
            child = self._block(pointer)
            if child is None:
                return
            yield child
            pointer = self._get(child, 'next')

    def child(self, group: Optional[Block], name: str, kind: int) -> Optional[Block]:
        """The child ``name`` of type ``kind`` in ``group``; ``None`` if absent or unreadable."""
        if group is None or self._get(group, 'type') != IDP_GROUP:
            return None
        try:
            for child in self._children(group):
                raw = self._get(child, 'name')
                if raw is not None and text_from_bytes(raw) == name:
                    return child if self._get(child, 'type') == kind else None
        except _Aborted:
            return None
        return None

    def root(self, pointer) -> Optional[Block]:
        """The group an ``ID.properties`` or ``ID.system_properties`` pointer names."""
        return self._block(pointer)

    def int_value(self, prop: Optional[Block]) -> Optional[int]:
        return None if prop is None else self._get(prop, 'data.val')
