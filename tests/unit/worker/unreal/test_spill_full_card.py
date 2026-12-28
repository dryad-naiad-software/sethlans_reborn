# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A render that ended because the card's own memory ran out (Unreal on Linux, #782): its memory report says
that the job did not fit, so the manager corrects the result of the memory test, unless another program may have
filled the card or nobody can tell.
"""
import pytest

from sethlans_worker_agent import config_unreal
from sethlans_worker_agent.unreal_executor import memory_report, spill
from tests._unreal_system import WINDOWS

from ._card_fault_world import XID, Machine, cards_in_use  # noqa: F401 - the fixture
from ._executor_fakes import phase_run, trace
from ._memory_report_fakes import job_run, render_run
from .test_vulkan_failures import CARD_FULL

AT_GATE = 900


@pytest.fixture(autouse=True)
def _margin(monkeypatch):
    monkeypatch.setattr(config_unreal, 'PILOT_OTHERS_MARGIN_MB', 512)


def watch(others=AT_GATE, at_gate=AT_GATE, **state):
    """No shared figure and no reference, as for a card nobody can ask how much spilled."""
    found = spill.SpillWatch(reference_mb=None, used_at_gate_mb=at_gate, margin_mb=256, others_peak_mb=others)
    for name, value in state.items():
        setattr(found, name, value)
    return found


def launch(spill_watch, ran_out=True, phase='render'):
    used = trace({1: 15000})
    used.spill = spill_watch
    run = phase_run(phase, vram=used)
    run.memory_ran_out = ran_out
    return run


@pytest.mark.parametrize('others', [0, AT_GATE, AT_GATE + 512])
def test_the_job_filled_the_card_itself(others):
    """#782: other programs use up to 512 MB more than when the job was let on the card, as for a memory test."""
    runs = [launch(watch(others))]
    found = spill.outcome(runs)
    assert (found.spilled, found.cause, found.others_peak_mb) == (True, spill.SELF, others)
    values = spill.summary_values(runs)
    assert (values['spilled'], values['spill_cause']) == (1, 'self')


@pytest.mark.parametrize('runs', [
    [launch(watch(AT_GATE + 513))],
    [launch(watch(None))],
    [launch(watch(at_gate=None))],
    [launch(None)],
    [launch(watch(), ran_out=False)],
    [launch(watch()), launch(watch(), ran_out=False)],
    [launch(watch(), phase='warmup')],
], ids=['another program', 'no figure per process', 'use at the gate unknown', 'no readings', 'memory did not run out',
        'the retry went well', 'warm-up'])
def test_what_nobody_can_tell_stays_unknown(runs):
    """#782: null and never contention: nobody saw which program filled the card."""
    found = spill.outcome(runs)
    assert (found.spilled, found.cause) == (None, None)


def test_a_card_that_ran_out_corrects_a_measured_no():
    """#782: some cards on Linux do tell the overflow; a small one is no proof that the job fits."""
    measured = {'reference_mb': 100, 'samples': 9, 'shared_peak_mb': 120}
    assert spill.outcome([launch(watch(**measured), ran_out=False)]).spilled is False
    assert spill.outcome([launch(watch(**measured))]).cause == spill.SELF
    assert spill.outcome([launch(watch(AT_GATE + 513, **measured))]).spilled is False


def _sampled(*samples):
    """The launch whose samples show ``(the job's own use, the card's use)``."""
    seen = watch(others=None)
    for own, card in samples:
        seen.observe(None, own, card)
    return launch(seen)


def test_memory_that_is_still_freed_is_no_other_program_s():
    """#782: the processes and the card are read one after the other, so the last sample can miss a job that ends."""
    found = spill.outcome([_sampled((15763, 15900), (0, 15900))])
    assert (found.spilled, found.cause, found.others_peak_mb) == (True, spill.SELF, 137)


@pytest.mark.parametrize('samples', [
    [(0, 14000), (1900, 15900)],
    [(0, 14000), (0, 15900)],
], ids=['seen beside the job', 'the job never held memory'])
def test_a_program_that_filled_the_card_before_the_job_is_not_the_job(samples):
    """#782: its use is over that at the gate as soon as the job holds memory; before that nothing is known."""
    assert spill.outcome([_sampled(*samples)]).spilled is None


def test_a_squeeze_by_another_program_stays_one():
    seen = watch(reference_mb=100, samples=9, spilled_seen=True, contention_seen=True)
    assert spill.outcome([launch(seen)]).cause == spill.CONTENTION


def test_the_report_tells_the_manager(tmp_path):
    """#782: with no shared figure and the peak of a card that never read as full."""
    run = render_run(tmp_path, max_job=14100, spill_watch=watch())
    run.memory_ran_out = True
    body = memory_report.body(job_run([run]))
    assert (body['spilled'], body['spill_cause'], body['shared_peak_mb'], body['job_peak_mb']) == (
        True, 'self', None, 14100)


@pytest.mark.parametrize('lines, messages, values, ran_out', [
    (CARD_FULL, (), {}, True),
    (CARD_FULL, (XID,), {}, True),
    ((), (XID,), {}, False),
    ((), (), {}, False),
    (CARD_FULL, (), {'system': WINDOWS}, False),
], ids=['full', 'full and a driver fault', 'driver fault', 'other failure', 'Windows'])
def test_a_failed_start_keeps_what_its_log_says(tmp_path, monkeypatch, cards_in_use,  # noqa: F811
                                                lines, messages, values, ran_out):
    """#782: a full card wins over what the driver reports about the end of such a start."""
    machine = Machine(tmp_path, monkeypatch, *messages, lines=lines, **values)
    machine.start(phase='render')
    assert machine.runner.runs[-1].memory_ran_out is ran_out
