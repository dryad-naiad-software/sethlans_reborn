# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render on a card whose overflow nobody can tell (UL-MEM-2; #752): ``spilled`` stays unknown, and a card that
filled up while rendering is one warning on the job.
"""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.gpu_memory.types import Asked
from sethlans_worker_agent.unreal_executor import job_run_summary, spill
from sethlans_worker_agent.unreal_executor.runner_types import VramTrace
from sethlans_worker_agent.unreal_executor.summary import Summary
from sethlans_worker_agent.unreal_executor.vram import GpuMem, GpuMemoryReading
from tests.unit.worker.unreal._executor_fakes import phase_run

CARD, PID = 'pci:0000:01:00.0', 4242
TOTAL = 16000          # the gate fills a card up to 14880 MB
OWN = frozenset({PID})


def launch(*used, shared=None, asked=True, phase='render'):
    """A launch whose samples show the card's own use ``used``; ``shared``: its overflow in MB, when known."""
    watch = spill.SpillWatch(reference_mb=100, used_at_gate_mb=500, margin_mb=256, job_id=42)
    trace = VramTrace(spill=watch)
    for number, card_used in enumerate(used, start=1):
        trace.add(GpuMemoryReading(float(number), 'fake', (GpuMem(0, 'Card', TOTAL, card_used, None, None, CARD),),
                                   measures_card=True, per_pid={CARD: {PID: 9000}},
                                   per_pid_shared=None if shared is None else {CARD: {PID: shared}},
                                   asked=Asked((CARD,), OWN) if asked else None), OWN)
    return phase_run(phase, vram=trace)


def test_a_full_card_is_one_warning_and_spilled_stays_unknown():
    """The fullest sample over the render launches, once; never "did not spill"."""
    runs = [launch(9000, 14990, 14950), launch(15500)]
    [text] = spill.card_full_warnings(runs)
    assert '15500 of 16000 MB' in text
    assert spill.outcome(runs).spilled is None and spill.summary_values(runs)['spilled'] == ''


@pytest.mark.parametrize('run', [launch(14880), launch(15500, shared=0), launch(15500, asked=False),
                                 launch(15500, phase='warmup')],
                         ids=['at the line', 'overflow is measured', 'windows', 'not a render'])
def test_no_warning(run):
    assert spill.card_full_warnings([run]) == []


def test_no_warning_when_only_some_samples_lack_the_overflow_figure():
    """UL-MEM-2: the samples that have it already say whether the render spilled."""
    run = launch(15500)
    trace = run.outcome.vram
    trace.add(GpuMemoryReading(2.0, 'fake', (GpuMem(0, 'Card', TOTAL, 9500, None, None, CARD),), measures_card=True,
                               per_pid={CARD: {PID: 9000}}, per_pid_shared={CARD: {PID: 0}}, asked=Asked((CARD,), OWN)),
              OWN)
    assert trace.spill.full_card == (15500, TOTAL) and trace.spill.samples == 1
    assert spill.card_full_warnings([run]) == [] and spill.outcome([run]).spilled is False


def test_the_warning_reaches_the_job_summary():
    runner = SimpleNamespace(profile_reset='', user_cvars='', config=SimpleNamespace(zen_port=1), zen_ok=True,
                             runs=[launch(15500)], collisions=())
    summary = Summary()
    job_run_summary.from_runner(summary, runner)
    assert summary.warnings() == (spill.CARD_FULL_WARNING.format(used=15500, total=TOTAL),)
