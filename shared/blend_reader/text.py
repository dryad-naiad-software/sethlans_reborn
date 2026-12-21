# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The text rule of the scene reader (Blender scenes SC-RD-6, SC-RD-7,
SC-RD-10).

The bytes up to the first NUL are decoded as UTF-8 with replacement;
control characters (Unicode ``Cc``), format characters (``Cf``, which hold
the bidi controls U+061C, U+200E, U+200F, U+202A-U+202E and U+2066-U+2069,
and zero-width characters) and line and paragraph separators (``Zl``,
``Zp``) are removed, as ``shared.unreal.unc`` does; the result is cut to
``max_chars``. ``clean_str`` applies the same cleaning to a ``str``.
"""
import unicodedata

NAME_CHARS = 258
PATH_CHARS = 1024
ENGINE_CHARS = 32

REMOVED_CATEGORIES = frozenset({'Cc', 'Cf', 'Zl', 'Zp'})


def clean_str(value: str, max_chars: int = NAME_CHARS) -> str:
    """``value`` without control, format or separator characters, at most ``max_chars`` long."""
    kept = (ch for ch in value if unicodedata.category(ch) not in REMOVED_CATEGORIES)
    return ''.join(kept)[:max_chars]


class Cleaned(str):
    """Text from which the rule removed a character; ``+`` keeps the mark (UR-SC-3: such a path is refused)."""

    def __add__(self, other):
        return Cleaned(str.__add__(self, other))

    def __radd__(self, other):
        return Cleaned(str.__add__(str(other), str(self)))


def text_from_bytes(raw: bytes, max_chars: int = NAME_CHARS) -> str:
    """The text rule on a fixed-size ``char[]`` field.

    A result that lost a character (a control, format or separator character, or a byte that
    was not UTF-8) is a ``Cleaned``, so a path check can see it ran on altered text.
    """
    end = raw.find(b'\x00')
    if end >= 0:
        raw = raw[:end]
    decoded = raw.decode('utf-8', errors='replace')
    cleaned = clean_str(decoded, max_chars)
    altered = '\ufffd' in decoded or len(clean_str(decoded, len(decoded))) != len(decoded)
    return Cleaned(cleaned) if altered else cleaned
