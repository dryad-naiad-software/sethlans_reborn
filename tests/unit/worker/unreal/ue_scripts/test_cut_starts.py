# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The camera cuts the warm-up knows of a sequence that has cuts of its own **and** shot tracks (#802): only its own were
read, so a warm-up counted for the whole sequence although it never visited the shots.
"""
import pytest

from sethlans_worker_agent.unreal_executor import warm_ranges
from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.sequence._pieces import piece_params
from tests.unit.worker.unreal.test_ue_scripts import PRESET, SEQ, run

SHOTS, CUTS = ue.MovieSceneCinematicShotTrack, ue.MovieSceneCameraCutTrack


def _prep(tmp_path, monkeypatch, *tracks):
    """The prep result's cuts and playback range, as the worker gets them."""
    assets = {PRESET: ue.graph(), SEQ: ue.Sequence(0, 1000, tracks)}
    result, error, _world = run(tmp_path, monkeypatch, assets, frame=50)
    assert error is None, result
    return result['camera_cut_starts'], tuple(result['playback_range'])


def _own(*cuts):
    return CUTS([ue.Section(start, end) for start, end in cuts])


def _piece():
    return piece_params(start=200, end=229, lead=0, shots=[[3, 200, 230]]).piece


def test_the_cuts_of_the_sequence_and_of_its_shots_are_both_known(tmp_path, monkeypatch):
    """#802: sorted, without doubles, and only what a shot section shows; a disabled one shows nothing."""
    shots = SHOTS([ue.shot(0, 100, [(0, 60), (60, 90), (120, 150)]),              # the last begins after the section
                   ue.shot(100, 200, [(0, 10), (10, 400)], offset_frames=10),     # the first ended before the section
                   ue.shot(200, 300, []), ue.shot(300, 400, [(0, 100)], active=False)])
    cuts, _playback = _prep(tmp_path, monkeypatch, _own((0, 500), (500, 1000)), shots)
    assert cuts == [0, 60, 100, 200, 500]


def test_a_subsequence_without_cuts_counts_from_its_start(tmp_path, monkeypatch):
    """#802: it brings new content in the middle of the sequence's one cut."""
    subsequence = ue.MovieSceneSubTrack([ue.shot(300, 400, [])])
    assert _prep(tmp_path, monkeypatch, _own((0, 1000)), subsequence)[0] == [0, 300]


@pytest.mark.parametrize('tracks,expected', [
    ([_own((0, 500), (500, 1000))], [0, 500]),
    ([SHOTS([ue.shot(0, 100, [(0, 60), (120, 150)]), ue.shot(100, 200, [(0, 10)])])], [0, 100, 120]),
], ids=['own cuts only', 'shot tracks only'])
def test_a_sequence_without_the_mixture_keeps_its_cuts(tmp_path, monkeypatch, tracks, expected):
    """#802: exactly the cuts it had."""
    assert _prep(tmp_path, monkeypatch, *tracks)[0] == expected


def test_a_piece_warms_the_other_shots_before_it_counts_for_all(tmp_path, monkeypatch):
    """#802: with the own cut alone the plan was [0, 200], and it counted for the whole sequence."""
    shots = SHOTS([ue.shot(n * 100, n * 100 + 100, [(0, 100)]) for n in range(10)])
    plan = warm_ranges.plan(_piece(), *_prep(tmp_path, monkeypatch, _own((0, 1000)), shots))
    assert (plan.frames, plan.counts_for) == (list(range(0, 1000, 100)), (warm_ranges.WHOLE,))


def test_beyond_the_visit_limit_a_piece_counts_for_its_own_frames(tmp_path, monkeypatch):
    """#802: 100 shots under one cut of the sequence; #806: a memory test visits the first frame of all of them."""
    shots = SHOTS([ue.shot(n * 10, n * 10 + 10, [(0, 10)]) for n in range(100)])
    cuts, playback = _prep(tmp_path, monkeypatch, _own((0, 1000)), shots)
    plan = warm_ranges.plan(_piece(), cuts, playback)
    assert (plan.frames, plan.counts_for) == ([200, 210, 220], ((200, 229),))
    assert warm_ranges.steps([50], cuts, playback, 24).cuts == tuple(range(0, 1000, 10))
