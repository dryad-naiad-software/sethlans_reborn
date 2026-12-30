# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for the known lead of a sound run (#854): a Movie Render Graph
render drops the first 7 frames of a run with lead-in, and a run whose
offset could not be measured is corrected by exactly those.

Covers: when the drop counts and how many samples it is at several frame
and sample rates, counted as Unreal counts them; that the worker lets Unreal
drop them for the same lead-ins; the correction of the first and a later
part with and without the preset's sound offset; ``measured`` unchanged;
the warning's words; the cut keeps its length and lies on the picture.
"""

import wave
from types import SimpleNamespace

import pytest
from sethlans_worker_agent.unreal_executor import cvars, farm_defaults

from shared.unreal.sound_result import known_lead
from workers.services.sound_cut import cut_shot
from workers.services.sound_runs import run_entry, run_warnings

RATE = 48_000
LEAD_24 = 14_000
PRESET = '/Game/P.P'
HEAD = "Sound for shots sh010–sh010 could not be lined up automatically (low_confidence: shots disagree); "
MOVED = "it was moved 292 ms later, because Unreal leaves out the first 7 frames of this part's sound. "
REMAINS = ("Sounds may still start up to about one frame late, on a very busy computer two. To correct that, set a sound "
           "offset for preset /Game/P.P; a negative number moves the sound earlier.")


def _offset(status='low_confidence', samples=None):
    return {'status': status, 'offset_samples': samples, 'reason': 'shots disagree', 'shots': []}


def _entry(lead, override=None, offset=None, lead_in=8):
    job = SimpleNamespace(pk=7, start_frame=72, end_frame=143, unreal_lead_in_frames=lead_in)
    return run_entry(job, offset or _offset(), RATE, override, {}, lead)


class TestKnownLead:
    """#854: how many samples Unreal dropped."""

    @pytest.mark.parametrize('rate, num, den, samples', [
        (48_000, 24, 1, 14_000), (48_000, 30, 1, 11_200), (48_000, 60, 1, 5_600), (44_100, 24, 1, 12_859),
        (48_000, 24_000, 1001, 14_014), (48_000, 30_000, 1001, 11_207),  # 1601.6 a frame: Unreal drops whole samples
    ])
    def test_seven_frames_at_the_runs_own_rates(self, rate, num, den, samples):
        assert known_lead('graph', 8, False, rate, num, den) == samples

    @pytest.mark.parametrize('kind, lead_in, skipped, num, den', [
        ('graph', 0, False, 24, 1), ('graph', 6, False, 24, 1),  # the first part; too little lead-in (#834)
        ('graph', 8, True, 24, 1),                               # Unreal reported that it dropped nothing
        ('legacy', 8, False, 24, 1),
        (None, 8, False, 24, 1), ('graph', 8, False, None, None),
    ])
    def test_none_without_the_drop_or_without_the_facts(self, kind, lead_in, skipped, num, den):
        assert known_lead(kind, lead_in, skipped, RATE, num, den) == 0

    @pytest.mark.parametrize('lead_in', [0, 6, 7, 8])
    def test_the_worker_lets_unreal_drop_for_the_same_lead_ins(self, lead_in):
        frames = int(cvars.critical_tier(lead_in)[farm_defaults.SOUND_START_CVAR])
        assert known_lead('graph', lead_in, False, RATE, 24, 1) == frames * 2_000


class TestCorrection:
    """#854: the known lead and the preset's offset together, so one offset fits every part."""

    @pytest.mark.parametrize('lead, override, samples, source', [
        (0, None, 0, 'none'), (0, -40, -1_920, 'override'),
        (LEAD_24, None, 14_000, 'known_lead'), (LEAD_24, -40, 12_080, 'override'), (LEAD_24, 0, 14_000, 'override'),
    ])
    def test_a_run_that_was_not_measured(self, lead, override, samples, source):
        entry = _entry(lead, override)
        assert (entry['applied_samples'], entry['applied_source'], entry['known_lead_samples']) == (samples, source, lead)

    def test_a_measured_run_is_never_corrected_twice(self):
        entry = _entry(LEAD_24, -40, _offset('measured', 13_904))
        assert (entry['applied_samples'], entry['applied_source'], entry['known_lead_samples']) == (13_904, 'measured', 0)

    @pytest.mark.parametrize('lead, override, text', [
        (LEAD_24, None, MOVED + REMAINS),
        (LEAD_24, -40, MOVED + "The preset's sound offset of -40 ms was added. " + REMAINS),
        (0, -40, "the preset's sound offset of -40 ms was applied."),
        (0, None, "no correction was applied. Set a sound offset for preset /Game/P.P to correct it."),
    ])
    def test_the_warning_says_what_was_applied_and_what_may_remain(self, lead, override, text):
        entry = _entry(lead, override)
        assert run_warnings(_offset(), RATE, entry['applied_source'], entry['applied_samples'], {1: 'sh010'}, PRESET,
                            entry['known_lead_samples']) == [HEAD + text]


def test_the_cut_lies_on_the_picture_and_keeps_its_length(tmp_path):
    """#854: a sound due at frame 74 of a part [72, 76) rendered from frame 64, in a file that lost its first 7 frames."""
    source, target = tmp_path / 'run.wav', tmp_path / 'cut.wav'
    due = (74 - 64) * 2_000 - LEAD_24
    with wave.open(str(source), 'wb') as writer:
        writer.setparams((1, 2, RATE, 0, 'NONE', ''))
        writer.writeframes(b'\0\0' * due + b'\1\0' + b'\0\0' * (12 * 2_000 - due - 1))
    entry = _entry(LEAD_24)
    cut_shot(str(source), str(target), (72, 76), entry['r0'], (24, 1), entry['applied_samples'])
    with wave.open(str(target), 'rb') as reader:
        data = reader.readframes(reader.getnframes())
    assert (len(data) // 2, data.index(b'\1') // 2) == (4 * 2_000, 2 * 2_000)
