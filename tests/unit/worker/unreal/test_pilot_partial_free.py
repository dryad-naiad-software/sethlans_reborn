# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Issue #791: memory that Unreal frees between two reads is not another program's use of the card.

On Linux a card's use is read first and the use per process after it. When Unreal frees a part of its memory in
between, the difference looked like another program's. Unreal's use in the sample before is therefore taken when it
is the larger one. A real program is under-read by what Unreal freed in that one second at most, so it shows in the
next sample in which Unreal frees nothing. Every reading here goes through the launch's real ``VramTrace``.
"""
import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.gpu_memory.types import Asked
from sethlans_worker_agent.unreal_executor import spill
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict
from sethlans_worker_agent.unreal_executor.runner_types import VramTrace
from sethlans_worker_agent.unreal_executor.vram import GpuMem, GpuMemoryReading
from tests.unit.worker.gpu_memory import _nvidia_fixtures as smi
from tests.unit.worker.gpu_memory._fdinfo_fixtures import CARD_A, amdgpu, make_proc
from tests.unit.worker.gpu_memory._linux_fakes import AMD, NVIDIA, PIDS_FLAG, QUERY_GPU_FLAG, amd_files, make_host
from tests.unit.worker.unreal._executor_fakes import phase_run
from tests.unit.worker.unreal.test_job_flow_card import IDLE_KEY
from tests.unit.worker.unreal.test_pilot_last_sample import (
    FULL, OWN, PRE, TOTAL, UNREAL, failed_pilot, sampled_twice, traced)
from tests.unit.worker.unreal.test_pilot_others_bands import measuring_flow

GATE, REFERENCE, OVER = 300, 1000, 5000     # a render's gate reading, its shared reference, a shared use over it


@pytest.fixture(autouse=True)
def _margin(monkeypatch):
    monkeypatch.setattr(config_unreal, 'PILOT_OTHERS_MARGIN_MB', 512)


class TestTheRealReaders:
    """#791: the card's figure is from before the memory was freed, the process's from after."""

    @pytest.fixture
    def host(self, mocker, monkeypatch):
        return make_host(mocker, monkeypatch)

    def test_nvidia(self, host):
        def listed(mib):
            return smi.listing(smi.gpu_block(smi.BUS_A, (UNREAL, 'G', 'editor', f'{mib} MiB')))
        host.card('0000:01:00.0', NVIDIA)
        host.outputs = {QUERY_GPU_FLAG: '0, 00000000:01:00.0, 16303, 12000, Test Card\n', PIDS_FLAG: listed(11700)}
        trace = sampled_twice(host, lambda: host.outputs.update({PIDS_FLAG: listed(9000)}))
        assert (trace.max_job, trace.max_others, trace.others_at_max) == ({0: 11700}, {0: 300}, {0: 300})

    def test_amd(self, host, tmp_path):
        host.card(CARD_A, AMD, files=amd_files(TOTAL, 12000))
        host.proc_root = make_proc(tmp_path / 'before', {UNREAL: [amdgpu(vram='11700 MiB')]})
        after = make_proc(tmp_path / 'after', {UNREAL: [amdgpu(vram='9000 MiB')]})
        trace = sampled_twice(host, lambda: setattr(host, 'proc_root', after))
        assert (trace.max_job, trace.max_others, trace.others_at_max) == ({0: 11700}, {0: 300}, {0: 300})


class TestTheVerdict:
    """#791: neither handed back nor given more memory than it used."""

    def test_a_pilot_on_a_full_card_does_not_fit(self, tmp_path):
        flow = failed_pilot(tmp_path, traced((PRE, 0), (FULL, 24100), (FULL, 15000), (15300, 7000), (7300, 0)))
        metrics = flow.run().metrics
        assert (metrics.verdict, metrics.peak_mb, metrics.others_added_mb) == ('does_not_fit', FULL - PRE, 0)

    def test_a_pilot_that_fits_gets_nothing_added(self, monkeypatch, tmp_path):
        flow = measuring_flow(monkeypatch, tmp_path, 0, 12000)
        flow.runner.runs[-1].outcome.vram = traced((PRE, 0), (12000, 11700), (12000, 9000), (9300, 9000))
        metrics = flow.run().metrics
        assert (metrics.peak_mb, metrics.verdict, metrics.others_added_mb) == (12000 - PRE, 'fits', 0)


class TestAnotherProgramIsStillNoticed:
    """#791: a program of 5000 MB that comes while Unreal frees memory is seen in full, one steady sample later."""

    @pytest.mark.parametrize('samples', [
        ((12000, 11700), (14300, 9000), (14300, 9000)),
        ((12000, 11700), (14300, 9000), (17000, 11700), (14300, 9000)),
        ((12000, 11700), (17000, 11700)),
    ], ids=['Unreal frees and stays there', 'its use goes up and down each second', 'Unreal frees nothing'])
    def test_in_full(self, samples):
        assert traced((PRE, 0), *samples).max_others == {1: PRE + 5000}

    def test_while_unreal_frees_memory_in_every_sample_only_the_last_step_is_missing(self):
        trace = traced((12000, 11700), (15300, 10000), (14300, 9000), (13300, 8000))
        assert trace.max_others == {1: PRE + 5000 - 1000}

    def test_a_full_card_gives_no_verdict(self, tmp_path):
        """It pushes Unreal off the card: hidden in that sample, seen in the next."""
        assert traced((FULL, 24100), (FULL, 15000)).max_others == {1: 300}
        with pytest.raises(LocalConflict, match="other programs' use of the pilot's graphics card rose"):
            failed_pilot(tmp_path, traced((PRE, 0), (FULL, 24100), (FULL, 15000), (FULL, 15000), (FULL, 0))).run()


def test_a_reading_that_takes_both_at_once_counts_as_before():
    """Windows reads card and processes in one collect: Unreal's use of that very sample counts (#791)."""
    assert traced((12000, 11700), (12000, 9000), linux=False).max_others == {1: 3000}


def render(*samples, shared=OVER):
    """A render launch with a spill watch on a card that tells the shared use; ``samples`` as for ``traced``."""
    watch = spill.SpillWatch(reference_mb=REFERENCE, used_at_gate_mb=GATE, margin_mb=256)
    trace = VramTrace(spill=watch)
    for second, (used, own) in enumerate(samples, start=1):
        trace.add(GpuMemoryReading(
            float(second), 'amdgpu-sysfs', (GpuMem(1, 'Card', TOTAL, used, None, None, IDLE_KEY),),
            measures_card=True, per_pid={IDLE_KEY: {UNREAL: own}}, per_pid_shared={IDLE_KEY: {UNREAL: shared}},
            asked=Asked((IDLE_KEY,), OWN)), OWN)
    return phase_run('render', {1: PRE}, {1: PRE}, trace)


class TestSpill:
    """#791: the same figure decides whether a render spilled by itself or was pushed out."""

    def test_memory_freed_between_the_reads_is_no_contention(self):
        result = spill.outcome([render((FULL, 24100), (FULL, 20000), (20300, 20000))])
        assert (result.spilled, result.cause, result.others_peak_mb) == (True, spill.SELF, 300)

    def test_a_render_that_filled_its_card_and_freed_memory_at_the_end(self):
        run = render((FULL, 24100), (FULL, 15000), shared=0)
        run.memory_ran_out = True
        result = spill.outcome([run])
        assert (result.spilled, result.cause) == (True, spill.SELF)

    def test_a_program_that_pushes_the_render_out_is_contention(self):
        """The first over sample hides it, the second does not; a spill needs both."""
        result = spill.outcome([render((8300, 8000), (8300, 5000), (8300, 5000))])
        assert (result.spilled, result.cause, result.others_peak_mb) == (True, spill.CONTENTION, 3300)

    def test_also_when_it_keeps_pushing(self):
        result = spill.outcome([render((8300, 8000), (8300, 5000), (8300, 4000))])
        assert result.cause == spill.CONTENTION
