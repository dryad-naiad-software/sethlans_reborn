# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for the arithmetic of the render estimates (#857): plain numbers and a given "now"."""

from datetime import datetime, timedelta, timezone

import pytest

from workers.services import estimate_rules as rules

NOW = datetime(2026, 1, 2, 12, 0, tzinfo=timezone.utc)


def _ago(seconds):
    return NOW - timedelta(seconds=seconds)


def test_the_pace_weighs_pieces_by_their_work():
    """#857: all seconds over all work, so a long piece counts more than a short one."""
    assert rules.pace_of([(10, 100), (30, 180)]) == 7


def test_no_finished_piece_has_no_pace():
    """#857: nothing is estimated before the first piece is finished."""
    assert rules.pace_of([]) is None


@pytest.mark.parametrize('work, elapsed, percent', [
    (1, 25, 25), (4, 100, 25), (1, 94.6, 95), (1, 5000, 95), (1, 0, 0), (1, -30, 0),
], ids=['quarter', 'four-units', 'just-below-the-cap', 'far-too-long', 'just-started', 'clock-jumped-back'])
def test_percent_done(work, elapsed, percent):
    """#857: the elapsed time over the expected time as a whole number, 0 to 95."""
    assert rules.percent_done(work, _ago(elapsed), 100, NOW) == percent


def test_a_running_piece_without_a_start_has_done_nothing():
    """#857: a missing start time counts as 0, not as an error."""
    assert rules.percent_done(1, None, 100, NOW) == 0


def test_the_work_left_is_shared_by_the_running_pieces():
    """#857: ten units left, less the half and the quarter already done, on two machines."""
    assert rules.seconds_left(10, [(1, _ago(50)), (1, _ago(25))], 100, NOW) == pytest.approx(462.5)


def test_never_less_than_the_longest_running_piece():
    """#857: two pieces run, a long fresh one and a short nearly finished one: the long one decides."""
    assert rules.seconds_left(11, [(10, _ago(0)), (1, _ago(90))], 100, NOW) == pytest.approx(1000)


def test_a_piece_that_takes_too_long_still_needs_time():
    """#857: past its expected time a piece stays at 95 %, so the time left never reaches 0."""
    assert rules.seconds_left(1, [(1, _ago(9999))], 1000, NOW) == pytest.approx(50)


def test_nothing_running_has_no_time_left():
    """#857: no number while nothing renders."""
    assert rules.seconds_left(5, [], 100, NOW) is None


@pytest.mark.parametrize('seconds, shown', [
    (0, 60), (59, 60), (89, 60), (90, 120), (569, 540), (570, 600), (599, 600),
    (600, 600), (749, 600), (750, 900), (7199, 7200), (7200, 7200), (8099, 7200), (8100, 9000), (100000, 100800),
])
def test_rounding(seconds, shown):
    """#857: at least a minute; to 1 minute below 10, to 5 minutes below 2 hours, to 30 minutes above."""
    assert rules.shown_seconds(seconds) == shown
