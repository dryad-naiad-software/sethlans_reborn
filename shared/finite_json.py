# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one reader of JSON that comes from a client (#650): every number fits a
finite float, and nothing is nested deeper than :data:`MAX_DEPTH`.

Python's ``json`` reads ``1e999`` as infinity, which is not JSON and later
ends in a server error (``int(inf)``, a database's JSON check); an integer
too large for a float does the same wherever it is read as one.  A deeply
nested value reads fine and then fails in a related field's lookup, a
serializer or a database.
"""
import json
import math

#: Lists and objects inside one another, the outermost counted.  Our clients send at most 5; MariaDB's
#: JSON check stops at 31 and MySQL's JSON type at 100.
MAX_DEPTH = 20


def loads(text):
    """``json.loads`` with both limits; ``NaN`` and ``Infinity`` are refused too.  Every refusal is a ``ValueError``."""
    try:
        value = json.loads(text, parse_float=_finite, parse_int=lambda digits: _finite(digits, int), parse_constant=_finite)
    except RecursionError:
        raise ValueError('nested too deeply') from None
    _check_depth(value)
    return value


def _finite(text, kind=float):
    """``kind(text)``, or ``ValueError`` when no finite float can hold the number."""
    if not math.isfinite(float(text)):
        shown = text if len(text) <= 24 else f'{text[:20]}...'
        raise ValueError(f'Out of range number: {shown}')
    return kind(text)


def _check_depth(value):
    """``ValueError`` when *value* nests deeper than :data:`MAX_DEPTH`; level by level, never recursive."""
    level = [value] if isinstance(value, (dict, list)) else []
    for _ in range(MAX_DEPTH):
        level = [child for item in level for child in (item.values() if isinstance(item, dict) else item)
                 if isinstance(child, (dict, list))]
        if not level:
            return
    raise ValueError('nested too deeply')
