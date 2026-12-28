# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #789: the last sample of an Unreal that ends is not another program's use of the card.

On Linux a card's use and its use per process are read one after the other. When Unreal ends in between, the card
still reads full and none of its processes is listed. A memory test that filled its card was then handed back
("other programs' use of the pilot's graphics card rose") instead of giving ``does_not_fit``.

A program that really takes the card is still noticed: before Unreal holds any of the card, while it starts and
while it runs. Every reading here goes through the launch's real ``VramTrace``.
"""
import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.gpu_memory.types import Asked
from sethlans_worker_agent.unreal_executor import pilot_flow
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict
from sethlans_worker_agent.unreal_executor.runner_types import VramTrace
from sethlans_worker_agent.unreal_executor.vram import GpuMem, GpuMemoryReading
from tests.unit.worker.gpu_memory import _nvidia_fixtures as smi
from tests.unit.worker.gpu_memory._fdinfo_fixtures import CARD_A, amdgpu, make_proc
from tests.unit.worker.gpu_memory._linux_fakes import AMD, NVIDIA, PIDS_FLAG, QUERY_GPU_FLAG, amd_files, make_host
from tests.unit.worker.unreal._executor_fakes import phase_run
from tests.unit.worker.unreal.test_job_flow_card import IDLE_KEY
from tests.unit.worker.unreal.test_pilot_flow_failure import failing_flow, launch
from tests.unit.worker.unreal.test_pilot_others_bands import measuring_flow

UNREAL = 4100
OWN = frozenset({UNREAL})
TOTAL = 24560                     # the usable line is 22840
PRE = 300                         # the card before every launch of these flows
FULL = 24400


@pytest.fixture(autouse=True)
def _margin(monkeypatch):
    monkeypatch.setattr(config_unreal, 'PILOT_OTHERS_MARGIN_MB', 512)


def traced(*samples, linux=True):
    """The trace of one launch; ``samples`` are ``(card used, Unreal's own, 0 when it is not listed)``."""
    trace = VramTrace()
    for second, (used, own) in enumerate(samples, start=1):
        trace.add(GpuMemoryReading(
            float(second), 'nvidia-smi' if linux else 'pdh', (GpuMem(1, 'Card', TOTAL, used, None, None, IDLE_KEY),),
            measures_card=True, per_pid={IDLE_KEY: {UNREAL: own} if own else {}},
            asked=Asked((IDLE_KEY,), OWN) if linux else None), OWN)
    return trace


def failed_pilot(tmp_path, render, warmup=None):
    runs = [launch(tmp_path, 'warmup', 0), launch(tmp_path, 'render', 0)]
    runs[0].outcome.vram, runs[1].outcome.vram = warmup or traced((9000, 8700)), render
    return failing_flow(tmp_path, runs)


class TestWhatTheReadersGive:
    """#789: the card is read first; an Unreal that ends after that is not listed and holds 0, which is not unknown."""

    @pytest.fixture
    def host(self, mocker, monkeypatch):
        return make_host(mocker, monkeypatch)

    @staticmethod
    def until_the_end(host, end):
        """One sample while Unreal runs and one whose processes are read after ``end()``."""
        trace = VramTrace()
        for second in (1.0, 2.0):
            backend = host.backend()
            backend._clock = lambda at=second: at
            assert backend.open() is True
            trace.add(backend.sample(OWN), OWN)
            end()
        assert trace.samples == 2
        return trace

    def test_nvidia(self, host):
        host.card('0000:01:00.0', NVIDIA)
        host.outputs = {QUERY_GPU_FLAG: '0, 00000000:01:00.0, 16303, 15900, Test Card\n',
                        PIDS_FLAG: smi.listing(smi.gpu_block(smi.BUS_A, (UNREAL, 'G', 'editor', '15763 MiB')))}
        trace = self.until_the_end(host, lambda: host.outputs.update({PIDS_FLAG: smi.IDLE}))
        assert (trace.max_used, trace.max_others, trace.others_at_max) == ({0: 15900}, {0: 137}, {0: 137})

    def test_amd(self, host, tmp_path):
        host.card(CARD_A, AMD, files=amd_files(TOTAL, FULL))
        host.proc_root = make_proc(tmp_path / 'running', {UNREAL: [amdgpu(vram='24200 MiB')]})
        ended = make_proc(tmp_path / 'ended')
        trace = self.until_the_end(host, lambda: setattr(host, 'proc_root', ended))
        assert (trace.max_used, trace.max_others, trace.others_at_max) == ({0: FULL}, {0: 200}, {0: 200})


class TestTheVerdict:
    """#789: what the memory test reports when Unreal ends between the two reads."""

    @pytest.mark.parametrize('samples', [
        ((PRE, 0), (12000, 11700), (FULL, 24100), (FULL, 0)),
        ((PRE, 0), (12000, 11700), (FULL, 0)),              # the only full sample is the odd one
        ((PRE, 0), (12000, 11700), (FULL, 0), (FULL, 0)),
    ], ids=['full before', 'only full sample', 'two odd samples'])
    def test_a_pilot_that_filled_its_card_and_ended_does_not_fit(self, tmp_path, samples):
        flow = failed_pilot(tmp_path, traced(*samples))
        metrics = flow.run().metrics
        assert (metrics.verdict, metrics.saturated, metrics.others_added_mb) == ('does_not_fit', True, 0)
        assert metrics.peak_mb == FULL - PRE and flow.summary.get('pilot_others_rise_mb') == '0'

    def test_a_warm_up_that_ended_that_way(self, tmp_path):
        flow = failed_pilot(tmp_path, traced((9000, 8700)), warmup=traced((PRE, 0), (FULL, 24100), (FULL, 0)))
        assert flow.run().metrics.verdict == 'does_not_fit'

    @pytest.mark.parametrize('card_at_the_end', [12000, 12100])
    def test_a_pilot_that_fits_gets_nothing_added(self, monkeypatch, tmp_path, card_at_the_end):
        """Clear of full, the whole card counted as others' use would double the peak."""
        flow = measuring_flow(monkeypatch, tmp_path, 0, 12000)
        flow.runner.runs[-1].outcome.vram = traced((PRE, 0), (12050, 11750), (card_at_the_end, 0))
        metrics = flow.run().metrics
        assert (metrics.peak_mb, metrics.verdict, metrics.others_added_mb) == \
            (max(12050, card_at_the_end) - PRE, 'fits', 0)


class TestAnotherProgramIsStillNoticed:
    """#789: leaving that sample out hides no program that took the card before Unreal or beside it."""

    @pytest.mark.parametrize('samples', [
        ((23000, 0), (FULL, 1400)),
        ((23000, 0), (23000, 0)),
        ((9000, 0), (PRE, 0), (FULL, 24100), (FULL, 0)),
        ((PRE, 0), (5000, 4700), (FULL, 9000), (FULL, 0)),
        ((PRE, 0), (FULL, 24100), (FULL, 0), (FULL, 9000)),
    ], ids=['before Unreal is on the card', 'Unreal never gets there', 'gone before Unreal starts', 'while it runs',
            'after a sample without Unreal'])
    def test_no_verdict(self, tmp_path, samples):
        with pytest.raises(LocalConflict, match="other programs' use of the pilot's graphics card rose"):
            failed_pilot(tmp_path, traced(*samples)).run()

    def test_in_the_prep_which_holds_nothing_on_the_card(self):
        run = phase_run('prep', {1: PRE}, {1: PRE}, traced((PRE, 0), (3000, 0), (PRE, 0)))
        assert pilot_flow.others_rise([run]) == (2700, 'prep')


def test_a_reading_that_takes_both_at_once_counts_as_before():
    """Windows reads card and processes in one collect (``asked`` is not set): every sample counts (#789)."""
    assert traced((12000, 11700), (12000, 0), linux=False).max_others == {1: 12000}
