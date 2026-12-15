# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-7: the per-frame ``Time: ... (Saving: ...)`` lines of Blender 4.5 and 5.x two-frame runs."""
from pathlib import Path

import pytest

from sethlans_worker_agent.utils.render_time_parser import parse_frame_times

FIXTURES = Path(__file__).parent / 'fixtures'


@pytest.mark.parametrize('name, expected', [('blender_4_5_two_frames.txt', [5.75, 5.49]),
                                            ('blender_5_2_two_frames.txt', [5.52, 5.30])])
def test_one_time_per_frame(name, expected):
    """BM-7: Blender 4.5 (no prefix, progress lines with ``Time:`` and no space) and 5.x give one time per frame."""
    assert parse_frame_times((FIXTURES / name).read_text(encoding='utf-8')) == expected


def test_a_time_line_without_saving_is_not_counted():
    """BM-7: ``Time: `` alone is not a per-frame line; hours are read."""
    text = "Fra:1 | Time: 00:05.00 | Sample 1/2\nTime: 01:02:03.50 (Saving: 00:00.01)\n"
    assert parse_frame_times(text) == [3723.5]
