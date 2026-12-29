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


class TestPlan:

    def test_the_lead_in_start_the_shot_starts_and_the_cuts_inside_the_range(self):
        """FR-SW-6; #802: the lead-in's frames were visited too, so they are marked."""
        piece = piece_params(start=100, end=129, lead=30, shots=[[3, 100, 115], [4, 115, 130]]).piece
        assert warm_ranges.plan(piece, [0, 50, 80, 115, 130, 500]) == ([70, 80, 100, 115], (70, 129))

    @pytest.mark.parametrize('shots,marked', [(64, (0, 639)), (65, (0, 639)), (100, (0, 639))])
    def test_shots_beyond_the_64_visits_are_not_marked(self, shots, marked):
        """#802: the warm-up visits 64 frames at most; what it leaves out stays cold."""
        rows = [[i + 1, i * 10, i * 10 + 10] for i in range(shots)]
        piece = piece_params(start=0, end=shots * 10 - 1, lead=0, shots=rows).piece
        assert warm_ranges.plan(piece, []) == (list(range(0, 640, 10)), marked)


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
