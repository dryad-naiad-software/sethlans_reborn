# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cycles' samples and feature set from the scene's ``cycles`` ID-property
group (Blender scenes SC-RD-6, D7).

Which group, by the header version:

* saved by 4.x or older (below 500): ``ID.properties`` only. 4.x renders
  from it, and 5.0 rebuilds ``system_properties`` from it on load; a 5.0
  file saved again by 4.5 keeps a dangling ``system_properties`` pointer,
  which is ignored;
* saved by 5.0 or newer: a non-zero ``ID.system_properties`` decides
  alone. 5.0 copies a 4.x file's ``cycles`` group there on load and leaves
  the stale one in ``properties``, so when the system group cannot be read
  the value is ``None``, never the stale one (#428). ``properties`` is read
  only when the system pointer is 0.

A file is "old" when Blender's Cycles versioning still applies to it,
``bpy.data.version <= (3, 0, 25)`` (``version_update.py`` v4.5.0
``:216-244``): the header version below 300, or 300 with
``FileGlobal.subversion`` at most 25. For an old file the reader reports
what Blender renders:

* a stored ``samples`` is range-checked first (1 to 2**24), so a stored
  -5 is ``None``, never 25;
* an unset ``samples`` (no child, no ``cycles`` group, or no ID properties
  at all: Blender gives every scene ``scene.cycles``) is Blender's
  versioned default: 10 up to (2, 76, 8) (``:146-151``), else 128;
* with ``use_square_samples`` an ``IDP_INT`` other than 0, the value is
  squared and capped at 2**24, as Blender clamps the property.

Whatever cannot be read (an unreadable ``subversion`` where the version
test needs it, a list cut short, a child of another type) gives ``None``.
A file that is not old keeps the stored value, or ``None`` when unset.
"""
from typing import Callable, Optional

from shared.blend_reader.idprops import ABSENT, IDP_GROUP, IDP_INT, IdProps

SAMPLES_MAX = 1 << 24
FEATURE_SETS = {0: 'SUPPORTED', 1: 'EXPERIMENTAL'}
_GROUP_FIELDS = ('id.system_properties', 'id.properties')
SYSTEM_PROPERTIES_FROM = 500  # header version of the first files Blender renders from system_properties


def is_old(version: Optional[int], subversion: Optional[int]) -> Optional[bool]:
    """``True`` when ``(version, subversion) <= (300, 25)``; ``None`` when it cannot be told."""
    if not isinstance(version, int):
        return None
    if version != 300:
        return version < 300
    return None if subversion is None else subversion <= 25


def versioned_default(version: int, subversion: Optional[int]) -> Optional[int]:
    """Blender's default for an unset ``samples`` in an old file: 10 up to (2, 76, 8), else 128."""
    if version != 276:
        return 10 if version < 276 else 128
    if subversion is None:
        return None
    return 10 if subversion <= 8 else 128


def _ranged(value) -> Optional[int]:
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 1 <= value <= SAMPLES_MAX else None


class CyclesGroup:
    """The ``cycles`` group of one scene and the values read from it."""

    def __init__(self, props: IdProps, get: Callable[[str], object], has_field: Callable[[str], bool],
                 version: int):
        self._props = props
        self.group = self._find(get, has_field, version)

    def _find(self, get, has_field, version: int):
        """The group block, ``ABSENT``, or ``None`` when it cannot be read.

        Below header version 500 only ``id.properties`` is read. From 500 on,
        the first root that is in the DNA and set decides; the next is read
        only when a field is missing or its pointer is 0 (#428).
        """
        fields = _GROUP_FIELDS if version >= SYSTEM_PROPERTIES_FROM else _GROUP_FIELDS[1:]
        for path in fields:
            pointer = get(path) if has_field(path) else 0
            if pointer == 0:
                continue
            found = None if pointer is None else self._props.find(self._props.root(pointer), 'cycles')
            if found is None or found is ABSENT:
                return found
            return found if self._props.kind(found) == IDP_GROUP else None
        return ABSENT

    def int_child(self, name: str):
        """The ``IDP_INT`` child's value, ``ABSENT``, or ``None`` when unreadable or of another type."""
        if self.group is None or self.group is ABSENT:
            return self.group
        found = self._props.find(self.group, name)
        if found is None or found is ABSENT:
            return found
        return self._props.int_value(found) if self._props.kind(found) == IDP_INT else None

    def samples(self, version: Optional[int], subversion: Optional[int]) -> Optional[int]:
        """``cycles_samples``: what Blender renders (module doc)."""
        stored = self.int_child('samples')
        old = is_old(version, subversion)
        if not old:
            return None if old is None else _ranged(stored)
        if stored is None:
            return None
        value = versioned_default(version, subversion) if stored is ABSENT else _ranged(stored)
        square = self.int_child('use_square_samples')
        if value is None or square is None:
            return None
        if square is not ABSENT and square != 0:
            value = min(value * value, SAMPLES_MAX)
        return value

    def feature_set(self) -> Optional[str]:
        """``cycles_feature_set``: the stored value as read (D9)."""
        value = self.int_child('feature_set')
        return FEATURE_SETS.get(value) if isinstance(value, int) else None
