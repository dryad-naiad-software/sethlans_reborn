# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Was one Unreal start on its card? Both proofs of a start on Vulkan (UL-CARD-4 to UL-CARD-7).

``CardWatch`` goes with the start (``RunSpec.card_watch``): the runner reads the
log lines into ``log`` (``vulkan_log.VulkanWatch``) and gives every reading of
the graphics memory to ``sample`` (``card_proof.MemoryProof``). A wrong line,
or a wrong sample of a render, ends the start at once. Then:

* ``check_run``, after every start: shown to be on another card, by the log or
  by the memory, is ``adapter_log``'s mismatch: alert, project refused, Unreal
  off after a second project;
* ``accept``, only once the start is found good and its result would be used:
  every line must have been there, and the memory must have been seen on the
  card. A missing line counts as another card. Missing memory says nothing about
  the project: the job goes back, and the second such start in a row takes the
  card out. A start that failed for its own reasons never costs the card.

A start without a watch (Windows, and every prep) follows ``adapter_log`` alone.
"""
from typing import Dict, FrozenSet, Iterable, Optional

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.gpu_memory import process_use
from sethlans_worker_agent.unreal_executor import adapter_log, card_proof, vulkan_launch
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict
from sethlans_worker_agent.unreal_executor.vulkan_log import VulkanWatch


class CardWatch:

    def __init__(self, choice, is_render: bool):
        self.key = choice.key
        self.log = VulkanWatch(choice.entry, choice.count)
        self.memory = card_proof.MemoryProof(choice.key, is_render)

    def sample(self, reading, own_pids: Optional[FrozenSet[int]], *, running: bool, window: bool) -> bool:
        """One reading, which may be cut to the job's card: its use per process still covers every card.

        ``own_pids``: the start's processes, ``None`` when not known. True when a render is on another card.
        """
        use = process_use.of_pids(reading, own_pids) if own_pids is not None else None
        if use is None:
            return False
        return self.memory.add(use.vram_mb, reading.taken_at, running=running, window=window)

    @property
    def unseen(self) -> bool:
        """No right sample yet: ask for every reading anew (#824)."""
        return not self.memory.right

    @property
    def proven(self) -> bool:
        return self.log.proven and self.memory.verdict() == card_proof.RIGHT


def for_start(choice, phase: str) -> Optional[CardWatch]:
    """The watch of a warm-up or render whose card was numbered by Vulkan, else ``None``."""
    if choice is None or choice.entry is None:
        return None
    return CardWatch(choice, phase == 'render')


def _mismatch(adapter: str, choice, runner) -> LocalConflict:
    return adapter_log.report(adapter, choice, runner.project or 'unknown', runner.disable_until_restart,
                              runner.add_alert, runner.asset_id)


def check_run(outcome, choice, runner, watch: Optional[CardWatch]) -> Optional[LocalConflict]:
    """After one start: the ``LocalConflict`` to raise when it was on another card (alert and refusal done), or None."""
    conflict = adapter_log.check_run(outcome, choice, runner)
    if conflict is None and watch is not None and watch.memory.verdict() == card_proof.WRONG:
        conflict = _mismatch(watch.memory.problem or watch.memory.early, choice, runner)
    return conflict


def accept(run, choice, runner) -> None:
    """Before the result of a good start is used; ``run`` is its ``phases.PhaseRun``. ``LocalConflict`` without proof."""
    watch = run.card_watch
    if watch is None:
        return
    if watch.log.missing(run.outcome.reason == 'exited', succeeded=True):
        raise _mismatch(adapter_log.UNKNOWN, choice, runner)
    if not watch.proven:
        raise vulkan_launch.without_proof(choice.key, choice.name, runner.add_alert)
    vulkan_state.proven(choice.key)


def all_proven(runs: Iterable) -> bool:
    """Every start in ``runs`` that opened a card was on it, as far as this system asks."""
    return all(run.card_watch is None or run.card_watch.proven for run in runs)


def summary_values(runs: Iterable) -> Dict[str, str]:
    """``card_key`` and ``card_proof`` of the job summary, from the last start that opened a card."""
    watches = [run.card_watch for run in runs if run.card_watch is not None]
    if not watches:
        return {}
    last = watches[-1]
    return card_proof.summary(last.key, last.log.proven, last.memory.verdict())
