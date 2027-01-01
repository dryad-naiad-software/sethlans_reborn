# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for manager/workers/image_assembler.py.

Tests the tile coordinate regex and assembly orchestration logic.
All Django ORM calls are mocked.
"""

import io
from unittest.mock import MagicMock, patch

import pytest
from PIL import Image

from tests._tiles16_files import join_tiles
from workers.image_assembler import _stitch_tiles
from workers.tile_images import MISPLACED_TILES, TILE_COORD_REGEX


def _tile_job(name, size, color):
    """A DONE tile job whose output is an in-memory PNG of *size* in *color*."""
    buffer = io.BytesIO()
    Image.new('RGBA', size, color).save(buffer, format='PNG')
    buffer.seek(0)
    job = MagicMock()
    job.name = name
    job.output_file.path = buffer
    return job


def _grid(count_x, count_y, size, *skip):
    """One DONE tile job of *size* for every place of the grid not in *skip* (``(y, x)``)."""
    return [
        _tile_job(f"P_Tile_{y}_{x}", size, (0, 0, 0, 255))
        for y in range(count_y) for x in range(count_x) if (y, x) not in skip
    ]


class TestStitchTiles:
    """Tile size check and paste positions (#392, VO-TILE-3, VO-TILE-4)."""

    def test_pastes_uneven_tiles_at_their_edges_y_from_bottom(self):
        """VO-TILE-4: 2x2 on 5x3 (x edges 0,2,5; y edges 0,1,3) pastes each tile at (edge_x[x], 3 - edge_y[y+1])."""
        colors = {(0, 0): (255, 0, 0, 255), (1, 0): (0, 255, 0, 255),
                  (0, 1): (0, 0, 255, 255), (1, 1): (255, 255, 0, 255)}
        spans_x, spans_y = [(0, 2), (2, 5)], [(0, 1), (1, 3)]
        jobs = [
            _tile_job(f"P_Tile_{y}_{x}", (spans_x[x][1] - spans_x[x][0], spans_y[y][1] - spans_y[y][0]), color)
            for (x, y), color in colors.items()
        ]

        data, ext = join_tiles(jobs, (5, 3), (2, 2), {})

        assert ext == '.png'
        with Image.open(io.BytesIO(data)) as result:
            assert result.size == (5, 3)
            # Row 0 at the top is tile row y=1; row 2 at the bottom is tile row y=0.
            assert [[result.getpixel((px, py)) for px in range(5)] for py in range(3)] == [
                [colors[(0, 1)]] * 2 + [colors[(1, 1)]] * 3,
                [colors[(0, 1)]] * 2 + [colors[(1, 1)]] * 3,
                [colors[(0, 0)]] * 2 + [colors[(1, 0)]] * 3,
            ]

    def test_tile_one_pixel_narrow_fails_with_size_message(self):
        """#392, VO-TILE-3: a 639 px tile where 1920 px in 3 columns expects 640; #644: 3x2 tiles fill a 3x2 grid."""
        jobs = [_tile_job("P_Tile_0_2", (639, 540), (0, 0, 0, 255)), *_grid(3, 2, (640, 540), (0, 2))]

        with pytest.raises(ValueError, match=r"^Tile 0, 2 is 639x540 px, expected 640x540\.$"):
            _stitch_tiles(jobs, (1920, 1080), (3, 2), {})

    @pytest.mark.parametrize('names', [
        ['P_Tile_0_0', 'Renamed'],
        ['P_Tile_0_0', 'P_Tile_0_0'],
        ['P_Tile_0_0', 'P_Tile_0_2'],
        ['P_Tile_0_0', 'P_Tile_0_1', 'P_Tile_0_1'],
        ['P_Tile_0_0'],
    ], ids=['no-place', 'place-twice', 'outside', 'one-too-many', 'one-missing'])
    def test_tiles_that_do_not_fill_the_grid_once_fail_before_any_image_is_read(self, names, mocker):
        """#644: VO-TILE-4; no image is opened and no file made, and the reason names no job."""
        jobs = [_tile_job(name, (2, 4), (0, 0, 0, 255)) for name in names]
        opened = mocker.patch('workers.tile_images.Image.open')
        made = mocker.patch('workers.image_assembler.tempfile.TemporaryFile')

        with pytest.raises(ValueError) as failure:
            _stitch_tiles(jobs, (4, 4), (2, 1), {})

        assert str(failure.value) == MISPLACED_TILES
        opened.assert_not_called()
        made.assert_not_called()


class TestTileCoordRegex:
    """Verify the regex that parses tile coordinates from job names."""

    def test_matches_standard_tile_name(self):
        m = TILE_COORD_REGEX.search("MyJob_Tile_0_0")
        assert m is not None
        assert m.groups() == ("0", "0")

    def test_matches_multi_digit_coordinates(self):
        m = TILE_COORD_REGEX.search("Render_Tile_12_34")
        assert m is not None
        assert m.groups() == ("12", "34")

    def test_extracts_last_tile_pattern(self):
        """When name has extra text, regex finds the trailing _Tile_Y_X."""
        m = TILE_COORD_REGEX.search("Project_Scene_Tile_2_3")
        assert m is not None
        assert m.groups() == ("2", "3")

    def test_no_match_without_tile_suffix(self):
        m = TILE_COORD_REGEX.search("SomeJobWithoutTiles")
        assert m is None

    def test_no_match_partial_tile_suffix(self):
        m = TILE_COORD_REGEX.search("Job_Tile_1")
        assert m is None

    def test_no_match_non_numeric(self):
        m = TILE_COORD_REGEX.search("Job_Tile_a_b")
        assert m is None

    def test_tile_at_end_of_string(self):
        """The regex uses $ anchor — pattern must be at the end."""
        m = TILE_COORD_REGEX.search("Job_Tile_0_1_extra")
        assert m is None

    def test_groups_are_strings(self):
        m = TILE_COORD_REGEX.search("X_Tile_5_9")
        assert m.group(1) == "5"
        assert m.group(2) == "9"


@pytest.fixture
def _row_still_assembling(mocker):
    """The locked re-read before the result is saved (#225) finds the row ASSEMBLING; no database."""
    mocker.patch('workers.image_assembler.transaction')
    mocker.patch('workers.image_assembler.lock_parent', return_value=MagicMock(status='ASSEMBLING'))


@pytest.mark.usefixtures('_row_still_assembling')
class TestAssembleTiledJobImage:
    """Test the assemble_tiled_job_image function's orchestration."""

    @patch("workers.image_assembler.TiledJob")
    def test_returns_early_on_not_found(self, MockTiledJob):
        from workers.image_assembler import assemble_tiled_job_image
        from workers.models import TiledJob

        MockTiledJob.DoesNotExist = TiledJob.DoesNotExist
        MockTiledJob.objects.get.side_effect = TiledJob.DoesNotExist

        # Should not raise, just log and return
        assemble_tiled_job_image("nonexistent-id")
        MockTiledJob.objects.get.assert_called_once_with(
            id="nonexistent-id"
        )

    @pytest.mark.parametrize("status", ["QUEUED", "ERROR", "DONE"])
    @patch("workers.image_assembler._stitch_tiles")
    @patch("workers.image_assembler.TiledJob")
    def test_a_row_not_assembling_is_left_alone(self, MockTiledJob, stitch, status):
        """#225: only a claimed (ASSEMBLING) row is assembled; nothing is saved or stitched."""
        from workers.image_assembler import assemble_tiled_job_image

        tj = MagicMock(status=status)
        MockTiledJob.objects.get.return_value = tj

        assemble_tiled_job_image("abc")

        stitch.assert_not_called()
        tj.save.assert_not_called()


class TestAssembleAnimationFrameImage:
    """Test the assemble_animation_frame_image orchestration."""

    @patch("workers.image_assembler.AnimationFrame")
    def test_returns_early_on_not_found(self, MockFrame):
        from workers.image_assembler import (
            assemble_animation_frame_image,
        )
        from workers.models import AnimationFrame

        MockFrame.DoesNotExist = AnimationFrame.DoesNotExist
        MockFrame.objects.select_related.return_value.get.side_effect = (
            AnimationFrame.DoesNotExist
        )

        assemble_animation_frame_image("missing-id")
        MockFrame.objects.select_related.assert_called_once()
