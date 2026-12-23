# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#645: the job count of an animation, for any whole-number range and step."""
from types import SimpleNamespace

import pytest

from workers.constants import TilingConfiguration
from workers.job_cap import animation_job_count


@pytest.mark.parametrize('start, end, step, expected', [
    (0, 10 ** 30, 1, 10 ** 30 + 1),
    (1, 10, 3, 4),
    (10, 1, 5, 0),
    (1, 10, 0, 0),
], ids=['past len()', 'stepped', 'end before start', 'step 0'])
def test_the_frames_are_counted_without_len(start, end, step, expected):
    """#645: ``len(range())`` raised ``OverflowError`` for a very large range and ``ValueError`` for step 0."""
    animation = SimpleNamespace(start_frame=start, end_frame=end, frame_step=step,
                                tiling_config=TilingConfiguration.NONE)
    assert animation_job_count(animation) == expected
