# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Did a start of Unreal fail because its graphics card stopped answering (#783)?

A start that goes silent is looked at while it runs (``silence_watch``). Unreal often ends by itself instead: it
notices the lost card and exits. So ``after_end`` looks once more into the kernel log, after the processes are gone,
when a start on a card failed: it hit a fatal line, ran into its time limit or exited with an error. Never after a
stop, on another card, or where the system has no such log (Windows).

* Unreal says that the card's own memory was full: no look. The driver may report the end of such a start too. The
  answer stays on the run (``PhaseRun.memory_ran_out``): the memory report of a render needs it (``spill``, #782).
* The driver reports a fault of this start (``card_fault.find_after_end``): that is the reason (``card_report``).
* The log cannot be read, as for many accounts: a lost device in Unreal's log counts as the fault, unless the card was
  seen full.

One or two faults change nothing, because they can be chance and the driver usually brings the card back. The third one
with no good Unreal job on the card in between has a consequence (``not_offered.card_fault``, ``note_good_job``). Faults
of more than one project, or of a project version that rendered well on another card of this computer, take the card out
of use; otherwise the project's version is refused and the card stays, so that one project cannot take every card of a
farm. Both last until the worker restarts.
"""
from typing import Optional, Sequence

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.unreal_executor import not_offered, pilot, render_check, system_table, vulkan_memory
from sethlans_worker_agent.unreal_executor.card_fault import FaultReader

DEVICE_LOST_RULE = 'gpu_device_lost'
DEVICE_LOST = 'could not be read; Unreal reports a lost device'  # stands where the driver's own words would


def _failed(outcome, lost: bool) -> bool:
    if outcome.reason == 'exited':
        return lost or outcome.exit_code not in (0, None)
    return outcome.reason in ('fatal', 'timeout')


def _stop_asked(spec) -> bool:
    if spec.shutdown_event is not None and spec.shutdown_event.is_set():
        return True
    return bool(spec.cancel is not None and spec.cancel())


def _fault(spec, run, lost: bool) -> str:
    outcome, system = run.outcome, system_table.find()
    address = key_address(spec.card_key)
    if system is None or not system.kernel_log or address is None or not _failed(outcome, lost):
        return ''
    run.memory_ran_out = vulkan_memory.log_says_full(run.log_path)
    if run.memory_ran_out:
        return ''
    reader = FaultReader(system.kernel_log, spec.launch.env, address[:3], outcome.started, lambda: _stop_asked(spec))
    fault = reader.fault_after_end(outcome.pids, outcome.started + outcome.wall_s, lost)
    if fault is not None:
        return fault
    if _stop_asked(spec):  # the look was cut short
        return ''
    return DEVICE_LOST if lost and not pilot.saturated([run]) else ''


def after_end(spec, run, project: str, asset_id: Optional[int], project_id: str = '') -> None:
    """Sets ``run.memory_ran_out`` and ``run.outcome.card_report``, and counts the fault. ``run``: the
    ``phases.PhaseRun`` of ``spec``; ``project`` (``refused_projects.project_key``), ``asset_id`` and
    ``project_id``: what it ran."""
    fault = _fault(spec, run, bool(run.outcome.rule_counts.get(DEVICE_LOST_RULE)))
    if fault:
        run.outcome.card_report = fault
        not_offered.card_fault(spec.card_key, fault, project, asset_id, project_id)


def note_good_job(runs: Sequence, project: str, measured: bool) -> None:
    """A job of ``project`` ended well: its card's count starts again. ``measured``: a pilot, which also ends well when
    its last start failed on a full card; that shows nothing."""
    on_card = [run for run in runs if run.card_watch is not None]
    if not on_card or any(run.outcome.card_report for run in on_card):
        return
    if not measured or render_check.phase_ok(on_card[-1].outcome):
        vulkan_state.recovered(on_card[-1].card_watch.key, project)
