# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#844, the worker's side: the untrusted ``whole_sounds`` of the prep result, the two warnings, the sounds Unreal
itself reports as not loaded in time, and the setting that lets it report them.
"""
import pytest

from sethlans_worker_agent.unreal_executor import command, wav_check, whole_sounds
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.unreal.sequence.test_audio_flow import _flow
from tests.unit.worker.unreal.test_command import EDITOR, JOB, MAP, MERGED, QUEUE, UPROJECT

LATE = ('[2026.12.30-11.34.47:497][  6]LogAudioStreamCaching: Verbose: GetLoadedChunk called for chunk index 2 of SoundWave '
        '{} when audio was not loaded yet. This will result in latency.')
SETTING = '[Core.Log]:LogAudioStreamCaching=Verbose'


def result(**changes):
    return {'changed': 3, 'left': [], 'left_count': 0, 'incomplete': False, 'seconds': 0.4, **changes}


def left(*names, count=None):
    return result(left=[[name, 'outside'] for name in names], left_count=len(names) if count is None else count)


def warnings(tmp_path, **kwargs):
    flow, _runner, _job = _flow(tmp_path, **kwargs)
    assert flow.run().sound is not None  # a warning never costs the sound
    return flow.summary.warnings(), flow.summary


class TestResult:

    @pytest.mark.parametrize('bad', [
        None, [], result(more=1), {k: v for k, v in result().items() if k != 'left'}, result(changed=-1),
        result(changed=True), result(left_count='1'), result(left=[['/Game/A', 'other']], left_count=1),
        result(left=[['/Game/A']], left_count=1), result(left=[['/Game/A', 'disk']], left_count=0),
        result(left=[['/Game/A', 'disk']] * 21, left_count=21), result(left_count=3),
        result(left=[['/Game/A', 'disk']] * 5, left_count=30), result(changed=10 ** 400), result(incomplete=0),
        result(seconds='1'), result(seconds=float('nan')), result(seconds=float('inf')), result(seconds=-0.1),
        result(seconds=10 ** 400)])
    def test_anything_else_fails_the_job(self, bad):
        with pytest.raises(JobFailure, match=r'invalid result \(whole_sounds\)'):
            whole_sounds.read({'whole_sounds': bad})

    def test_a_prep_result_without_it_fails_too(self):
        with pytest.raises(JobFailure, match='whole_sounds'):
            whole_sounds.read({})


class TestWarnings:

    def test_nothing_to_say(self, tmp_path):
        told, summary = warnings(tmp_path)
        assert told == () and (summary.get('whole_sounds'), summary.get('late_sounds')) == ('2', '0')

    def test_one_and_several_sounds_that_could_not_be_prepared(self):
        one, many = Summary(), Summary()
        whole_sounds.note(whole_sounds.read({'whole_sounds': left('/Engine/A/Noise\n')}), one)
        assert one.warnings() == ("Sethlans could not prepare 1 sound, so it may start about 0.1 to 0.15 seconds late if it "
                                  "begins in the middle of the sound: Noise.",)
        whole_sounds.note(whole_sounds.read({'whole_sounds': left(*[f'/X/S{i}' for i in range(20)], count=30)}), many)
        assert many.warnings()[0].endswith("the middle of the sound: S0, S1, S2, S3, S4 and 25 more.")

    def test_a_search_that_did_not_end_is_told(self):
        summary = Summary()
        whole_sounds.note(whole_sounds.read({'whole_sounds': result(incomplete=True)}), summary)
        assert summary.warnings() == (whole_sounds.INCOMPLETE,)

    def test_a_sound_unreal_names_as_late_is_told_once(self, tmp_path):
        told, summary = warnings(tmp_path, log_extra=[LATE.format('Music')] * 3 + [LATE.format('My Voice')])
        assert told == ("2 sounds may start about 0.1 to 0.15 seconds late, because Unreal had not loaded them in time: "
                        "Music, My Voice.",) and summary.get('late_sounds') == '2'

    def test_a_late_sound_the_first_warning_named_is_not_named_again(self, tmp_path):
        told, summary = warnings(tmp_path, log_extra=[LATE.format('Noise')], whole=left('/Engine/A/Noise'))
        assert len(told) == 1 and told[0].startswith('Sethlans could not prepare 1 sound')
        assert summary.get('late_sounds') == '1'


class TestLog:

    def _late(self, tmp_path, text):
        (tmp_path / 'r.log').write_text(text, encoding='utf-8')
        return wav_check.scan_log(tmp_path / 'r.log', 1 << 24)

    def test_a_name_across_two_pieces_of_the_log(self, tmp_path):
        line = LATE.format('Music')
        before = 'x' * (wav_check.CHUNK - line.index('Music') - 3) + '\n'  # the first piece ends inside the name
        assert self._late(tmp_path, before + line + '\n').late == ('Music',)

    def test_at_most_a_fixed_number_of_names(self, tmp_path):
        lines = '\n'.join(LATE.format(f'S{i}') for i in range(wav_check.MAX_LATE + 5))
        assert len(self._late(tmp_path, lines).late) == wav_check.MAX_LATE

    @pytest.mark.parametrize('line', ['Successfully parsed seektable', LATE.format('Seektable_Hum'),
                                      'when audio was not loaded yet'])
    def test_a_word_alone_is_no_fault_and_no_late_sound(self, tmp_path, line):
        """Names of sounds are in this log now, so the word alone must not fail a good render."""
        facts = self._late(tmp_path, line)
        assert not facts.fault and facts.late == (('Seektable_Hum',) if 'Hum' in line else ())


def test_only_a_sound_render_asks_unreal_for_the_late_sounds():
    """In the one engine settings token that every start has; no launch has a second one."""
    ctx = command.context_for(EDITOR, r'D:\uecache', 8668, graphics_adapter=1)

    def token(**kwargs):
        args = command.build_render(ctx, UPROJECT, MAP, QUEUE, JOB + r'\l.log', MERGED, **kwargs).args
        found, = [arg for arg in args if arg.lower().startswith('-ini:engine:')]
        return found
    assert token(audio=True) == f'{token()},{SETTING}' and SETTING not in token(pilot_launch=True)
