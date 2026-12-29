# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The frames a warm-up mark counts for (#802): the ranges themselves, and the marker file that holds them."""
import json

import pytest

from sethlans_worker_agent.unreal_executor import farm_defaults, warm_ranges, warmup
from tests.unit.worker.unreal.sequence._pieces import piece_params

NOW = 1_800_000_000.0
DAY = 24 * 3600


@pytest.fixture
def clock(monkeypatch):
    at = [NOW]
    monkeypatch.setattr(warmup, 'now', lambda: at[0])
    return at


@pytest.fixture
def path(tmp_path):
    return warmup.marker_path(tmp_path, '', 'b')


def _ranges(path):
    pairs = json.loads(path.read_text(encoding='utf-8'))['warmed']
    return [tuple(entry) for pair in pairs for entry in pair['ranges']]


PLAYBACK = (0, 1000)
WHOLE = (warm_ranges.WHOLE,)


class TestPlan:

    @pytest.fixture
    def piece(self):
        return piece_params(start=100, end=129, lead=30, shots=[[3, 100, 115], [4, 115, 130]]).piece

    def test_a_sequence_with_few_shots_is_warmed_whole(self, piece):
        """#802: the piece's own visits, the first frame and every cut that renders."""
        plan = warm_ranges.plan(piece, [-10, 50, 80, 115, 130, 500, 1000], PLAYBACK)
        assert (plan.frames, plan.counts_for) == ([0, 50, 70, 80, 100, 115, 130, 500], WHOLE)

    @pytest.mark.parametrize('cuts', [[], [1000]])
    def test_without_a_cut_only_the_own_frames_are_known(self, piece, cuts):
        """#802: nobody knows then whether other shots exist."""
        plan = warm_ranges.plan(piece, cuts, PLAYBACK)
        assert (plan.frames, plan.counts_for) == ([70, 100, 115], ((70, 129),))

    @pytest.mark.parametrize('visits,whole', [(64, True), (65, False)])
    def test_the_whole_sequence_takes_64_visits_at_most(self, piece, visits, whole):
        """#802: the piece alone needs 4 visits (its lead-in, 80, 100, 115); the first frame is one more."""
        cuts = [80, 115, *range(200, 200 + visits - 5)]
        plan = warm_ranges.plan(piece, cuts, PLAYBACK)
        assert plan.counts_for == (WHOLE if whole else ((70, 129),))
        assert (len(plan.frames) == visits) if whole else (plan.frames == [70, 80, 100, 115])

    @pytest.mark.parametrize('shots', [65, 256, 257])
    def test_a_piece_of_many_shots_becomes_warm_up_to_256(self, shots):
        """#802: with 64 visits at most, such a piece warmed up again every time."""
        rows = [[i + 1, i * 10, i * 10 + 10] for i in range(shots)]
        piece = piece_params(start=0, end=shots * 10 - 1, lead=0, shots=rows).piece
        plan = warm_ranges.plan(piece, [], (0, 5000))
        assert plan.frames == list(range(0, min(shots, 256) * 10, 10))
        assert plan.counts_for == ((0, min(shots, 256) * 10 - 1),)


def test_a_sequence_with_too_many_shots_counts_for_the_visited_ones():
    """#806: 1,000 shots of 10 frames; the job's own frame 5005 lies in the shot at 5000."""
    plan = warm_ranges.steps([5005], range(0, 10000, 10), (0, 10000), 24)
    assert len(plan.cuts) == 510 and (plan.cuts[0], plan.cuts[-1]) == (0, 9990)
    marked = {frame // 10 for first, last in plan.counts_for for frame in range(first, last + 1)}
    assert marked == {cut // 10 for cut in plan.cuts} | {500}
    assert all(first % 10 == 0 and last % 10 == 9 for first, last in plan.counts_for)


class TestMarks:

    def test_a_mark_counts_for_its_own_frames_only(self, path, clock):
        """#802: the bug; the mark did not say which frames were visited."""
        warmup.record_success(path, '/m', '/s', 'sha', (100, 129))
        needed = {frames: warmup.needs_warmup(path, '/m', '/s', 'sha', frames)
                  for frames in [(100, 129), (110, 110), (99, 110), (120, 130), (130, 160), warm_ranges.WHOLE]}
        assert [frames for frames, cold in needed.items() if not cold] == [(100, 129), (110, 110)]

    def test_several_marks_add_up_and_merge(self, path, clock):
        """#802: neighbours become one range, with the older time; a gap stays a gap until it is filled."""
        for minute, frames in enumerate([(100, 129), (160, 199), (120, 149)]):
            clock[0] = NOW + minute * 60
            warmup.record_success(path, '/m', '/s', 'sha', frames)
        assert _ranges(path) == [(100, 149, NOW), (160, 199, NOW + 60)]
        assert warmup.needs_warmup(path, '/m', '/s', 'sha', (110, 170))
        warmup.record_success(path, '/m', '/s', 'sha', (150, 159))
        assert _ranges(path) == [(100, 199, NOW)]
        assert not warmup.needs_warmup(path, '/m', '/s', 'sha', (110, 170))

    def test_each_range_expires_on_its_own(self, path, clock):
        """#802, #726: a newer neighbour never makes older frames younger, nor older ones it."""
        warmup.record_success(path, '/m', '/s', 'sha', (0, 99))
        clock[0] = NOW + 5 * DAY
        warmup.record_success(path, '/m', '/s', 'sha', (50, 149))
        assert _ranges(path) == [(0, 49, NOW), (50, 149, NOW + 5 * DAY)]
        assert not warmup.needs_warmup(path, '/m', '/s', 'sha', (0, 149))
        clock[0] = NOW + 11 * DAY
        assert warmup.needs_warmup(path, '/m', '/s', 'sha', (0, 149))
        assert not warmup.needs_warmup(path, '/m', '/s', 'sha', (50, 149))

    def test_a_mark_of_the_whole_sequence_replaces_the_ranges(self, path, clock):
        """#802: a memory test's warm-up, or a complete render of the sequence (#726)."""
        warmup.record_success(path, '/m', '/s', 'sha', (10, 20))
        warmup.record_success(path, '/m', '/s', 'sha')
        assert _ranges(path) == [(*warm_ranges.WHOLE, NOW)]

    def test_the_ranges_and_the_file_stay_bounded(self, path, clock, monkeypatch):
        """#802: the oldest ranges go first, and the file never grows beyond what is read back."""
        monkeypatch.setattr(warm_ranges, 'MAX_RANGES', 3)
        monkeypatch.setattr(warmup, 'MAX_MARKER_BYTES', 700)
        for n in range(5):
            clock[0] = NOW + n
            warmup.record_success(path, '/m', '/s', 'sha', (100 - n * 10, 101 - n * 10))
        assert [entry[0] for entry in _ranges(path)] == [60, 70, 80]
        for n in range(20):
            warmup.record_success(path, '/m', f'/s{n}', 'sha', (0, 9))
            assert path.stat().st_size <= 700
        assert not warmup.needs_warmup(path, '/m', '/s19', 'sha', (0, 9))

    def test_a_deeply_nested_file_does_not_count(self, path):
        """#802: the parser gives up on it with an error of its own kind."""
        path.parent.mkdir(parents=True)
        path.write_text('[' * 50000, encoding='utf-8')
        assert warmup.needs_warmup(path, '/m', '/s', 'sha')

    def test_one_warm_up_can_mark_several_ranges(self, path, clock):
        """#806: the shots a warm-up of a very long sequence visited."""
        warmup.record_success(path, '/m', '/s', 'sha', (0, 9), (20, 29), (30, 39))
        assert _ranges(path) == [(0, 9, NOW), (20, 39, NOW)]

    @pytest.mark.parametrize('ranges', [None, 'x', [[0, 9]], [[9, 0, NOW]], [['0', 9, NOW]], [[True, 9, NOW]],
                                        [[0, 9.5, NOW]], [None]])
    def test_unreadable_ranges_do_not_count(self, path, clock, ranges):
        """#802: the marker is a file; whatever it holds, the answer is a warm-up and not a crash."""
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'warmed': [{'map': '/m', 'sequence': '/s', 'ranges': ranges}],
                                    'farm_defaults_version': farm_defaults.FARM_DEFAULTS_VERSION,
                                    'cvars_sha256': 'sha'}), encoding='utf-8')
        assert warmup.needs_warmup(path, '/m', '/s', 'sha', (5, 5))
        warmup.record_success(path, '/m', '/s', 'sha', (5, 5))
        assert not warmup.needs_warmup(path, '/m', '/s', 'sha', (5, 5))
