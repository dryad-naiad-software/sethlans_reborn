# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Both proofs of a start on Vulkan, from the running process to the job's end (UL-CARD-4 to UL-CARD-7)."""
import dataclasses
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.gpu_memory.types import Asked, GpuMemoryReading, make_gpu
from sethlans_worker_agent.unreal_executor import (
    adapter_log, card_watch, job_run_summary, pilot_flow, refused_projects, vram)
from sethlans_worker_agent.unreal_executor.adapter_choice import Choice
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure, LocalConflict
from sethlans_worker_agent.unreal_executor.summary import Summary

from ._executor_fakes import outcome
from ._linux_cards import CARD, DRIVER, ENTRY, FIRST, GOOD_MAP, LINES, NAME, VULKAN_NAME, WRONG_LINE
from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, FakePs

KID = 4711
CHOICE = Choice(42, CARD, NAME, 2, 0x1002, 0x744C, 0xCC, ENTRY, 3)
ON_CARD, ON_FIRST, NOWHERE = {CARD: 900}, {FIRST: 900}, {}


@pytest.fixture(autouse=True)
def _clean():
    vulkan_state.reset_for_tests()
    adapter_log.reset_for_tests()
    vulkan_state.note(GOOD_MAP, 0.0)
    yield
    vulkan_state.reset_for_tests()
    adapter_log.reset_for_tests()


def reading(at, used, pid=KID):
    """A reading cut to the job's card, as ``phases`` hands it to the runner; ``used``: card -> MB of ``pid``."""
    whole = GpuMemoryReading(at, 'fake', tuple(make_gpu(n, NAME, 20464, 2000, None, key) for n, key in
                             enumerate((FIRST, CARD))), measures_card=True,
                             per_pid={key: {pid: used.get(key, 0)} for key in (FIRST, CARD)},
                             asked=Asked((FIRST, CARD), frozenset({pid})))
    return vram.only_card(whole, CARD)


class Runner(SimpleNamespace):
    """The ``PhaseRunner`` fields a proof is reported with."""

    def __init__(self):
        super().__init__(project='a' * 64, asset_id=5, alerts=[], disabled=[], runs=[])
        self.add_alert = lambda *args: self.alerts.append(args)
        self.disable_until_restart = self.disabled.append


def finished(lines=LINES, memory=(ON_CARD,), phase='render', **values):
    """``(run, runner)`` after one start with these log lines and samples."""
    watch = card_watch.for_start(CHOICE, phase)
    for line in lines:
        watch.log.line(line)
    for at, used in enumerate(memory):
        watch.sample(reading(float(at), used), frozenset({KID}), running=True, window=False)
    result = dataclasses.replace(outcome(**values), adapter_chosen=watch.log.chosen, adapter_found=watch.log.found,
                                 adapter_problem=watch.log.problem)
    return SimpleNamespace(phase=phase, outcome=result, card_watch=watch, log_path=None), Runner()


def ended(run, runner):
    """What the job does after the start: the check of every run, then of a good one; the text of the conflict."""
    conflict = card_watch.check_run(run.outcome, CHOICE, runner, run.card_watch)
    try:
        if conflict is not None:
            raise conflict
        card_watch.accept(run, CHOICE, runner)
    except LocalConflict as exc:
        assert exc.reason == 'local_conflict'
        return exc.message
    return ''


def test_a_start_with_both_proofs_counts_and_brings_its_card_back():
    """UL-CARD-6: a card that was out for a missing proof is offered again."""
    vulkan_state.unproven(CARD)
    vulkan_state.unproven(CARD)
    run, runner = finished()
    assert ended(run, runner) == '' and not runner.alerts and not vulkan_state.why_not(CARD)
    assert card_watch.summary_values([run]) == {'card_key': CARD, 'card_proof': 'log+memory'}
    assert card_watch.all_proven([run])


@pytest.mark.parametrize('lines, memory, phase, words', [
    ((WRONG_LINE, *LINES), (ON_CARD,), 'render', '0 of 3'),
    ((), (ON_CARD,), 'render', adapter_log.UNKNOWN),
    (LINES[1:], (ON_CARD,), 'warmup', adapter_log.UNKNOWN),
    (LINES, (ON_CARD, ON_FIRST), 'warmup', '0000:03:00.0'),
    (LINES, (ON_FIRST,), 'render', '0000:03:00.0'),
], ids=['wrong line', 'no lines', 'no number', 'memory elsewhere', 'memory elsewhere in a very short render'])
def test_a_start_on_another_card_blames_the_project(lines, memory, phase, words):
    """UL-CARD-4, UL-CARD-6, UL-CARD-7, #812: alert, project refused; the card itself stays."""
    run, runner = finished(lines, memory, phase)
    message = ended(run, runner)
    assert words in message and 'instead of 2' in message and runner.alerts[0][:3] == ('adapter_mismatch', CARD, NAME)
    assert refused_projects.count(refused_projects.ADAPTER) == 1 and not runner.disabled
    assert not vulkan_state.why_not(CARD) and not card_watch.all_proven([run])
    assert card_watch.summary_values([run])['card_proof'] == 'missing'


def test_two_starts_whose_memory_was_never_seen_cost_the_card_not_the_project():
    """UL-CARD-6, #824: handed back each time; only the second in a row takes the card out, before that."""
    for memory, is_out in (((NOWHERE,), False), ((ON_CARD,), False), ((NOWHERE,), False), ((NOWHERE,), True)):
        run, runner = finished(memory=memory)
        assert ('Too little of' in ended(run, runner)) is (memory == (NOWHERE,))
        assert (vulkan_state.why_not(CARD) == vulkan_state.UNPROVEN) is is_out and len(runner.alerts) == is_out
    assert not refused_projects.count(refused_projects.ADAPTER)


def test_a_very_short_render_on_its_card_counts():
    """#824: its largest reading was 238 MB, and the good result was thrown away."""
    run, runner = finished(memory=({CARD: 139, FIRST: 4}, {CARD: 238, FIRST: 4}))
    assert ended(run, runner) == '' and not runner.alerts and not vulkan_state.why_not(CARD)
    assert card_watch.summary_values([run])['card_proof'] == 'log+memory' and card_watch.all_proven([run])
    run, runner = finished((), memory=({CARD: 238, FIRST: 4},))     # the log must still name the card
    assert adapter_log.UNKNOWN in ended(run, runner) and not card_watch.all_proven([run])


@pytest.mark.parametrize('values', [{'reason': 'canceled', 'exit_code': 1}, {'reason': 'exited', 'exit_code': 1}])
def test_a_start_that_failed_or_was_stopped_early_costs_nothing(values):
    """UL-CARD-6: a project that fails before it opens a card must not take the card out."""
    run, runner = finished((), (), **values)
    assert card_watch.check_run(run.outcome, CHOICE, runner, run.card_watch) is None
    assert not runner.alerts and not vulkan_state.why_not(CARD)


def test_a_start_on_windows_has_no_watch():
    """UL-WIN-1: no proof is asked for and the summary has no new key."""
    choice = Choice(42, CARD, NAME, 1, 0x1002, 0x744C, 0xCC)
    assert card_watch.for_start(choice, 'render') is None and card_watch.for_start(None, 'prep') is None
    run, runner = SimpleNamespace(outcome=outcome(), card_watch=None), Runner()
    card_watch.accept(run, choice, runner)
    assert card_watch.all_proven([run]) and card_watch.summary_values([run]) == {}


class TestInTheRunner:
    """The real process runner feeds the watch."""

    def world(self, tmp_path, use, output=True, alive_ticks=9, **steps):
        world = World(tmp_path, kids=[FakePs(KID)])
        folder = tmp_path / 'output'
        folder.mkdir()
        if output:
            (folder / 'a.0001.png').write_bytes(b'x')
        world.log(*LINES)
        ticks = []

        def sample(timeout_s):
            ticks.append(1)
            if len(ticks) >= alive_ticks:
                for proc in world.procs.values():
                    proc.alive = False
            return reading(float(len(ticks)), use(len(ticks)), pid=ROOT_PID)
        watch = card_watch.for_start(CHOICE, 'render')
        return world.run(world.spec(vram_sample=sample, card_watch=watch, first_output_dir=folder)), watch, ticks

    def test_a_render_that_moves_to_another_card_is_ended_at_once(self, tmp_path):
        """UL-CARD-6, UL-CARD-7: at the first sample that shows it."""
        result, watch, ticks = self.world(tmp_path, lambda n: ON_CARD if n < 3 else ON_FIRST)
        assert (result.reason, len(ticks)) == ('adapter_mismatch', 3) and '0000:03:00.0' in result.detail
        assert 'instead of 2' in card_watch.check_run(result, CHOICE, Runner(), watch).message

    def test_a_right_render_runs_to_its_end_and_reports_the_device(self, tmp_path):
        """UL-CARD-4: the log's number reaches the outcome, which a memory test needs."""
        result, watch, _ticks = self.world(tmp_path, lambda n: ON_CARD, output=False, alive_ticks=3)
        assert result.reason == 'exited' and result.adapter_chosen == 2 and result.adapter_found and watch.proven

    def test_a_sample_taken_while_the_editor_ended_proves_nothing(self, tmp_path):
        """UL-CARD-6: its figures may be of a process that is gone."""
        result, watch, _ticks = self.world(tmp_path, lambda n: ON_CARD, alive_ticks=1)
        assert result.reason == 'exited' and not watch.proven


class TestPilot:

    def flow(self, run):
        return SimpleNamespace(choice=CHOICE, summary=Summary(), warmup_logs=[], runner=SimpleNamespace(runs=[run]))

    def test_the_card_and_driver_come_from_the_map(self):
        """UL-CARD-5: Unreal's Vulkan lines have neither a name nor a version text for the report."""
        run, _runner = finished()
        flow = self.flow(run)
        assert pilot_flow._adapter(flow, None, [run]) == VULKAN_NAME
        assert pilot_flow.driver(flow, None) == DRIVER.replace(' ', '-')
        assert flow.summary.get('driver_source') == 'vulkan'

    @pytest.mark.parametrize('lines, memory, released', [
        (LINES, (ON_CARD,), False), (LINES[:2], (ON_CARD,), True), (LINES, (NOWHERE,), True)])
    def test_a_measurement_needs_both_proofs_of_every_start(self, lines, memory, released):
        """UL-CARD-6: also of one that failed with a full card, whose figure would count as does not fit."""
        run, _runner = finished(lines, memory)
        if released:
            with pytest.raises(LocalConflict):
                pilot_flow.require_adapter_lines([run], VULKAN_NAME)
        else:
            pilot_flow.require_adapter_lines([run], VULKAN_NAME)

    @pytest.mark.parametrize('failed', [False, True])
    @pytest.mark.parametrize('warm, held, phase', [(1500, 186, 'render'), (186, 1500, 'warm-up')])
    def test_a_memory_test_over_before_its_peak_was_seen_reports_nothing(self, monkeypatch, warm, held, phase, failed):
        """#824: the peak decides which cards later renders may use. Neither the card nor the project is at fault, and
        a start that failed on a full card keeps its own reason."""
        runs = []
        for name, used in (('warmup', warm), ('render', held)):
            run, runner = finished(memory=({CARD: used, FIRST: 4},), phase=name)
            assert ended(run, runner) == '' and not runner.alerts
            runs.append(run)
        flow = self.flow(runs[0])
        flow.runner.runs, flow.params = runs, SimpleNamespace(is_pilot=True, job_id=1)
        flow.job = SimpleNamespace(output=None)
        monkeypatch.setattr(pilot_flow.output, 'collect_pilot', lambda *args: [])
        monkeypatch.setattr(pilot_flow, '_measure', lambda *args: pytest.fail('it was measured'))
        prep, result = SimpleNamespace(pilot_frames=()), SimpleNamespace()
        if failed:
            monkeypatch.setattr(pilot_flow.vulkan_memory, 'log_says_full', lambda path: True)
            monkeypatch.setattr(pilot_flow.pilot, 'saturated', lambda runs: True)
            monkeypatch.setattr(pilot_flow, 'check_others', lambda flow, runs: None)
            failure = JobFailure('the card was full')
            with pytest.raises(JobFailure) as error:
                pilot_flow.after_failure(flow, prep, failure, result)
            assert error.value is failure
        else:
            with pytest.raises(LocalConflict) as error:
                pilot_flow.collect(flow, result, prep, runs[-1], frozenset())
            text = error.value.message
            assert error.value.reason == 'local_conflict' and f'the {phase} of the memory test was over' in text
            assert 'log did not say' not in text and 'instead of' not in text
        assert not vulkan_state.why_not(CARD) and not vulkan_state.unproven(CARD)     # nothing was counted before
        assert not refused_projects.count(refused_projects.ADAPTER)


def test_the_job_summary_carries_the_proof():
    """UL-CARD-6: from the last start that opened a card."""
    run, _runner = finished()
    summary = Summary()
    runner = SimpleNamespace(runs=[run], profile_reset=0, user_cvars=0, collisions=[], zen_ok=True,
                             config=SimpleNamespace(zen_port=8668))
    job_run_summary.from_runner(summary, runner)
    assert (summary.get('card_key'), summary.get('card_proof')) == (CARD, 'log+memory')
