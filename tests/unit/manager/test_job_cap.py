# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-DO-5: the cap is on the count of jobs one request makes: exactly 100,000 is allowed."""
from workers.job_cap import MAX_JOBS_PER_REQUEST, animation_job_count, check_job_cap
from workers.models import Animation


def test_exactly_the_cap_is_allowed():
    """UR-DO-5: 100,000 is at the limit, not over it."""
    check_job_cap(MAX_JOBS_PER_REQUEST)
    animation = Animation(start_frame=1, end_frame=MAX_JOBS_PER_REQUEST, frame_step=1, tiling_config='NONE')
    assert animation_job_count(animation) == MAX_JOBS_PER_REQUEST
