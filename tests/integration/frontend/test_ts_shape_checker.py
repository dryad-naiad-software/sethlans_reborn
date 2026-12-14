# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""PR-7 (the web app types match the API): the contract checker reads numeric literal unions."""

from ._ts_shape_checker import TsShapes

_SHAPES = TsShapes("export type Level = 0 | 1 | 2 | 3;")


def test_numeric_literal_union_matches_equal_numbers_only():
    """A JSON number matches a TS numeric literal when equal; a bool or other value does not."""
    assert _SHAPES.errors(1, 'Level') == []
    assert _SHAPES.errors(4, 'Level')
    assert _SHAPES.errors(True, 'Level')
    assert _SHAPES.errors('1', 'Level')
