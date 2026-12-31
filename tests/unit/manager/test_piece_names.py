# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the plain names of frames and tiles (#875)."""

import pytest

from workers.piece_names import piece_name


@pytest.mark.parametrize('name, frame_id, tiled_id, within_frame, expected', [
    ('Film_Frame_0012', None, None, False, 'Frame 12'),
    ('Film_Frame_0012_Tile_1_2', 7, None, False, 'Frame 12, tile 1, 2'),
    ('Film_Frame_0012_Tile_1_2', 7, None, True, 'Tile 1, 2'),
    ('Close-up, 8K_Tile_1_2', None, 'x', False, 'Tile 1, 2'),
    # A plain frame can be renamed, so its number counts, not its name.
    ('Mine_Tile_1_2', None, None, True, 'Frame 12'),
    ('Odd name', None, 'x', False, 'Odd name'),
])
def test_the_name(name, frame_id, tiled_id, within_frame, expected):
    """#875: a piece is named by its place, never by the internal name of its job."""
    job = {'name': name, 'start_frame': 12, 'animation_frame_id': frame_id, 'tiled_job_id': tiled_id}
    assert piece_name(job, within_frame) == expected
