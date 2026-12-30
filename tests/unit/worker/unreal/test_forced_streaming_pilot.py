# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A pilot with texture streaming switched on by the farm (#732): what its render log says it rendered with (#826), the
reserve its peak gets, and what it reports.

The reserve goes on a result that would fit, on the figure that set the peak, never past the card's own memory
and never into ``others_added_mb``. The verdict, the reported peak and the later gates share that one number.
"""
import dataclasses

import pytest

from sethlans_worker_agent.unreal_executor import pilot, pilot_csv, pilot_flow, texture_streaming
from sethlans_worker_agent.unreal_executor.delivery import Outcome
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from tests.unit.worker.unreal._executor_fakes import phase_run, trace
from tests.unit.worker.unreal.test_delivery_card_key import KEY, _delivery
from tests.unit.worker.unreal.test_delivery_card_key import _flow as delivered_flow
from tests.unit.worker.unreal.test_pilot_flow_failure import LINE as BIG_LINE
from tests.unit.worker.unreal.test_pilot_flow_failure import failing_flow, launch
from tests.unit.worker.unreal.test_pilot_others_bands import measuring_flow

POOL = 'TextureStreaming/StreamingPool'
BASELINE = 1000


def render(used, total, baseline=BASELINE):
    return [phase_run('render', {0: baseline}, {0: baseline}, trace({0: used}, total=total))]


def measure(used, total=16303, csv=None, forced=True):
    return pilot.measure(render(used, total), csv, streaming_forced=forced)


class TestCapture:
    """#732: ``TextureStreaming/StreamingPool`` is 0 on every row without streaming, above 0 with it."""

    @pytest.mark.parametrize('rows,expected', [
        (['x,7000,0\n', 'x,8102,0\n'], (8102, 0.0)),
        (['x,7000,0\n', 'x,8102,2619.5\n', 'x,8000,1460\n'], (8102, 2619.5)),
        (['x,7000,0.25\n'], (7000, 0.25)),                 # on, however small: never rounded to off
        (['x,7000,nan\n', 'x,7100\n', 'x,7200,-1\n'], (7200, None)),
    ], ids=['off', 'on', 'small', 'unreadable'])
    def test_both_columns_are_read_in_one_pass(self, tmp_path, rows, expected):
        path = tmp_path / 'a.csv'
        path.write_text(f'EVENTS,{pilot_csv.COLUMN},{POOL}\n' + ''.join(rows), encoding='utf-8')
        assert pilot_csv.peaks(path) == expected

    @pytest.mark.parametrize('column,expected', [(POOL, (None, 1460.0)), (pilot_csv.COLUMN, (1460, None)),
                                                 ('Other', (None, None))])
    def test_a_column_that_is_not_there_is_none(self, tmp_path, column, expected):
        path = tmp_path / 'a.csv'
        path.write_text(f'EVENTS,{column}\nx,1460\n', encoding='utf-8')
        assert pilot_csv.peaks(path) == expected


def answer(value, frame=2):
    """What Movie Render Queue and the console write for the farm's start command (UE 5.8.4)."""
    at = f'[2026.12.30-00.14.41:361][{frame:3d}]'
    return (f'{at}LogMovieRenderPipeline: Executing Console Command "r.TextureStreaming" before shot starts.\r\n'
            f'{at}LogCsvProfiler: Display: CSVEvent "Cmd: r.TextureStreaming" [Frame {frame + 1}]\r\n'
            f'{at}r.TextureStreaming = "{value}"      LastSetBy: Constructor\r\n')


OVERRIDES = '[2026.12.30-00.14.40:844][  2]LogMovieRenderPipeline: Applying Game Override quality settings and cvars.\r\n'


class TestSeen:
    """#826: the live value of ``r.TextureStreaming``, printed at the start of every queue job."""

    @pytest.mark.parametrize('text,word', [
        (OVERRIDES + answer(1) + OVERRIDES + answer(1, 83), 'fully_load'),
        (OVERRIDES + answer(0), 'off'),
        (OVERRIDES + answer(1) + OVERRIDES + answer(0, 83), 'off'),        # one shot without it is enough
        (OVERRIDES, 'unknown'),
        ('', 'unknown'),
        (OVERRIDES + answer(1).rsplit('[2026', 1)[0], 'unknown'),          # asked, and Unreal ended before the answer
        ('[2026.12.30-00.14.41:361][  2]r.TextureStreaming = "0"\r\n', 'unknown'),  # a command that sets it
        ('[2026.12.30-00.14.41:361][  2]LogBlueprintUserMessages: r.TextureStreaming = "1"      LastSetBy: Code\r\n',
         'unknown'),
        ('[2026.12.30-00.14.41:361][  2]r.TextureStreamingOther = "1"      LastSetBy: Code\r\n', 'unknown'),
        ('r.TextureStreaming = "1"      LastSetBy: Constructor\n', 'fully_load'),
    ], ids=['on', 'off', 'off-in-one-shot', 'not-asked', 'empty', 'no-answer', 'set', 'other-text', 'other-name',
            'no-times'])
    def test_the_logs_answer(self, tmp_path, text, word):
        log = tmp_path / 'render.1.log'
        log.write_bytes(text.encode('utf-8'))
        assert texture_streaming.seen(log) == word

    def test_no_log(self, tmp_path):
        assert texture_streaming.seen(None) == texture_streaming.seen(tmp_path / 'none.log') == 'unknown'


class TestReserve:

    @pytest.mark.parametrize('total,line,highest', [(16303, 15161, 14649), (20464, 19031, 18519), (24560, 22840, 22328)])
    def test_the_highest_measured_use_that_passes(self, total, line, highest):
        """512 MB below the 93% line on every card; the reported peak is what the later gate compares."""
        passes, fails = measure(highest, total), measure(highest + 1, total)
        assert (passes.verdict, passes.peak_mb + BASELINE, passes.streaming_reserve_mb) == ('fits', line, 512)
        assert (fails.verdict, fails.peak_mb + BASELINE, fails.streaming_reserve_mb) == ('does_not_fit', line + 1, 512)
        assert fails.lower_bound_mb == fails.peak_mb and passes.lower_bound_mb is None
        assert measure(highest + 1, total, forced=False).verdict == 'fits'  # an ordinary pilot keeps its result

    @pytest.mark.parametrize('used,csv', [(15161, None), (14000, 14162)], ids=['card-full', 'over-by-the-csv'])
    def test_a_result_that_does_not_fit_anyway_gets_none(self, used, csv):
        plain, forced = measure(used, csv=csv, forced=False), measure(used, csv=csv)
        assert forced == plain and forced.verdict == 'does_not_fit' and forced.streaming_reserve_mb == 0

    @pytest.mark.parametrize('csv,source,card,csv_after', [(None, 'card', 9512, None), (8000, 'card', 9512, 8000),
                                                           (9500, 'csv', 9000, 10012)])
    def test_it_goes_on_the_figure_that_set_the_peak(self, csv, source, card, csv_after):
        metrics = measure(10000, csv=csv)
        assert (metrics.peak_source, metrics.card_delta_peak_mb, metrics.csv_local_used_peak_mb) == (source, card, csv_after)
        assert metrics.peak_mb == max(card, csv_after or 0) and metrics.others_added_mb == 0

    @pytest.mark.parametrize('csv', [None, 4712], ids=['card', 'csv'])
    def test_it_stops_at_the_cards_own_memory(self, csv):
        """A 6,144 MB card, full to 5,712 MB (its line is 5,713): only 432 MB are left to add."""
        metrics = measure(5712 if csv is None else 5000, total=6144, csv=csv)
        assert (metrics.peak_mb + BASELINE, metrics.streaming_reserve_mb, metrics.verdict) == (6144, 432, 'does_not_fit')

    def test_an_implausible_peak_is_judged_without_it(self):
        with pytest.raises(JobFailure, match=r'implausible GPU memory peak \(900 MB\)'):
            measure(1900)


class TestFlow:

    def _run(self, monkeypatch, tmp_path, pool=None, used=22000, rise=0, forced=True, text=answer(1)):
        """The 24,560 MB card at a 300 MB baseline; ``pool``: the capture's streaming pool column; ``text``: the log's
        end."""
        flow = measuring_flow(monkeypatch, tmp_path, rise, used)
        monkeypatch.setattr(pilot_flow.pilot_csv, 'collect', lambda *args: pilot_csv.CsvPeaks(None, pool))
        flow.force_streaming = forced
        render = flow.runner.runs[-1].log_path
        render.write_text(render.read_text(encoding='utf-8') + text, encoding='utf-8')
        return flow, flow.run()

    @pytest.mark.parametrize('pool,shown', [(2620.0, '2620'), (None, '')], ids=['capture', 'empty-capture'])
    @pytest.mark.parametrize('text,word', [(answer(1), 'fully_load'), (answer(0), 'off'), ('', 'unknown')])
    def test_it_reports_what_the_log_shows(self, monkeypatch, tmp_path, text, word, pool, shown):
        """#732: a project can keep streaming off by itself; the verdict counts all the same. #826: a short test's
        capture is empty, and the word is still known."""
        flow, result = self._run(monkeypatch, tmp_path, pool, text=text)
        assert result.texture_streaming == flow.summary.get('texture_streaming') == word
        assert flow.summary.get('pilot_streaming_pool_mb') == shown
        assert (result.metrics.verdict, result.metrics.peak_mb) == ('fits', 21700 + 512)
        assert flow.summary.get('pilot_streaming_reserve_mb') == '512'
        assert flow.summary.get('pilot_others_added_mb') == '0'

    def test_the_reserve_is_never_other_programs_use(self, monkeypatch, tmp_path):
        """Over the line only with the reserve: a verdict, never a release that blames another program."""
        _flow, result = self._run(monkeypatch, tmp_path, 2000.0, used=22700)
        assert (result.metrics.verdict, result.metrics.streaming_reserve_mb, result.metrics.others_added_mb) == \
            ('does_not_fit', 512, 0)

    def test_an_ordinary_pilot_is_unchanged(self, monkeypatch, tmp_path):
        flow, result = self._run(monkeypatch, tmp_path, 2000.0, forced=False)
        assert result.texture_streaming == '' and result.metrics.peak_mb == 21700
        assert 'streaming' not in flow.summary.text()

    @pytest.mark.parametrize('phase,text,word', [('render', answer(1), 'fully_load'), ('render', '', 'unknown'),
                                                 ('warmup', answer(1), 'unknown')])
    def test_a_failure_after_a_full_card(self, tmp_path, phase, text, word):
        """#826: the log of a render that failed says it too; a warm-up is no render."""
        run = launch(tmp_path, phase, BIG_LINE)
        run.log_path.write_text(run.log_path.read_text(encoding='utf-8') + text, encoding='utf-8')
        flow = failing_flow(tmp_path, [run])
        flow.force_streaming = True
        result = flow.run()
        assert (result.metrics.verdict, result.metrics.streaming_reserve_mb) == ('does_not_fit', 0)
        assert result.texture_streaming == word


class TestReport:

    def _body(self, flow):
        calls = []
        assert _delivery(calls).deliver(Outcome('success', flow=flow), integrity_ok=True).success
        [(_name, body)] = calls
        return body

    def test_a_forced_pilot(self):
        """The word is the render log's, not the prep's; a second test never asks for another."""
        flow = delivered_flow(KEY)
        metrics = dataclasses.replace(flow.metrics, streaming_reserve_mb=512)
        body = self._body(dataclasses.replace(flow, metrics=metrics, texture_streaming='off'))
        assert (body['texture_streaming'], body['streaming_possible'], body['streaming_reserve_mb']) == ('off', False, 512)

    @pytest.mark.parametrize('possible', [True, False])
    def test_an_ordinary_pilot(self, possible):
        flow = delivered_flow(KEY, 'implicit', 'off')
        flow.prep.streaming_possible = possible
        body = self._body(flow)
        assert (body['texture_streaming'], body['streaming_possible'], body['streaming_reserve_mb']) == ('off', possible, 0)
