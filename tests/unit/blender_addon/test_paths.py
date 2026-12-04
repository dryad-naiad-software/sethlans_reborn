# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Tile path expansion shared by the file lists (BA-PF-4).
"""
import pytest

from blender_addon.sethlans.core import paths


@pytest.mark.parametrize('path, number, expanded', [
    ("//tex/skin.<UDIM>.png", 1001, "//tex/skin.1001.png"),
    ("//tex/skin.<UDIM>.png", 1012, "//tex/skin.1012.png"),
    ("//tex/skin.<UVTILE>.png", 1001, "//tex/skin.u1_v1.png"),
    ("//tex/skin.<UVTILE>.png", 1010, "//tex/skin.u10_v1.png"),
    ("//tex/skin.<UVTILE>.png", 1011, "//tex/skin.u1_v2.png"),
    ("//tex/skin.<UVTILE>.png", 1012, "//tex/skin.u2_v2.png"),
])
def test_tile_token_expands_per_tile(path, number, expanded):
    """BA-PF-4: <UDIM> becomes the tile number; <UVTILE> becomes u<(n-1001)%10+1>_v<(n-1001)//10+1>."""
    assert paths.expand_tile(path, number) == expanded
