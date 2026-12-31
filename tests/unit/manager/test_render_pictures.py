# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for which finished pictures of a render are chosen for its strip (#867)."""

import pytest

from workers.services.render_pictures import places, with_newest


@pytest.mark.parametrize('finished, limit, expected', [
    (0, 12, []), (3, 12, [1, 2, 3]), (12, 12, list(range(1, 13))), (10, 4, [1, 4, 7, 10]),
    (13, 12, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 13]), (100_000, 3, [1, 50_000, 100_000]), (7, 1, [7]),
])
def test_places_are_spread_evenly(finished, limit, expected):
    """#867: the first and the last one, the others at equal steps between them, none twice."""
    assert places(finished, limit) == expected


@pytest.mark.parametrize('chosen, newest, expected', [
    ([1, 4, 7, 10], 7, [1, 4, 7, 10]), ([1, 4, 7, 10], 6, [1, 4, 6, 10]), ([1, 4, 7, 10], 2, [1, 2, 7, 10]),
    ([10], 3, [3]),
])
def test_the_one_finished_last_is_always_there(chosen, newest, expected):
    """#867: it takes the place of its nearest neighbour; the first one stays, unless there is room for one only."""
    assert with_newest(chosen, newest) == expected
