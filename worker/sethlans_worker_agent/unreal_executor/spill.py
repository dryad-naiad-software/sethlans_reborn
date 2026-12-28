# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spill-over into memory outside the card (Unreal per-machine memory test
FR-MT-S-2).

Every render launch of a job or a pilot gets a ``SpillWatch``
(``watch_for(gate, job_id)``, set on the phase runner by ``job_run``; the
phase runner gives one to each render launch, ``RunSpec.spill``). The
launch's ``VramTrace`` feeds it every attributed sample of the **whole**
launch, start-up spike included, on the runner thread: the job's own shared
usage on its card (its Job Object members in the reading's
``per_pid_shared``), their dedicated usage on the card (``per_pid``) and the
card's ``used``.

* **Over** sample: own shared > ``reference + margin``; ``reference`` is the
  gate's result ``shared_peak_mb`` (the pilot's own figure at the same size,
  spill rule), ``margin`` is ``unreal.spill_margin_mb`` (read when the watch is made).
* **Spilled** after ``OVER_SAMPLES`` (2) consecutive over samples; a sample
  without the job's shared figure on its card (no ``per_pid_shared``, or the
  card missing from it), without per-pid attribution (no Job Object), or no
  reading at all (none in time, or one without the job's card) breaks the
  run; a repeated reading is no new sample (``VramTrace.add``).
* **Cause**, at each over sample: ``others = card used - own dedicated``;
  ``others > used_at_gate + margin`` (``used_at_gate``: the card's ``used`` in
  the fresh gate's reading, ``GateResult.used_mb``) makes it ``contention``.
  Mixed causes count as contention: a spill is ``contention`` when **any**
  over sample of a run that reached ``OVER_SAMPLES`` was, else ``self``.
  After another program's squeeze the job's memory can stay in shared memory
  for a while, and calling those later samples ``self`` would mark the result
  does_not_fit for good, while a real self-overflow repeats on later jobs of
  the key and is reported again.
* ``spilled`` is ``None`` without a reference (a pilot, or a result whose
  ``shared_peak_mb`` is null), without ``used_at_gate``, or when no sample
  carried the job's shared figure (no reading, no ``per_pid_shared``: not
  Windows, a Windows build without the counter, no Job Object); then
  ``spill_cause`` is ``None`` too (NF-2: nothing is marked without evidence).

The job always runs on: the watch only records (one WARNING when a launch
first spills). ``outcome(runs)`` combines the render launches of a job (a
render retry is a second launch): spilled when any launch spilled,
``contention`` when any spilled launch's cause was, the largest figures.
``summary_values(runs)`` gives the FR-MT-S-2 summary keys.

On Linux a render can also end because the card's own memory ran out, and
Unreal's log says so (``PhaseRun.memory_ran_out``, ``exit_fault``). When the last
render launch ended so, that is a ``self`` spill even without shared figures
(#782); a contention the shared figures did show stays one. It holds as long as
other programs had at most ``unreal.pilot_others_margin_mb`` (512, as for a memory
test) more on the card than at the gate. When they had more, or no sample tells
their use beside the job's, nothing changes.

On Linux nothing tells how much a process spilled on an NVIDIA card
(UL-MEM-2): ``spilled`` otherwise stays ``None``, never False. The card's own use then
is all there is: over the gate's own line (``vram_gate.usable_mb``), in a
launch without a single shared figure, it becomes one job warning
(``card_full_warnings``).
"""
import logging
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Tuple

from sethlans_worker_agent import config_unreal
from shared.unreal.vram_gate import usable_mb

logger = logging.getLogger(__name__)

SELF, CONTENTION = 'self', 'contention'
OVER_SAMPLES = 2
CARD_FULL_WARNING = ("The graphics card was almost full while rendering ({used} of {total} MB). On this card the worker "
                     "cannot tell how much spilled into main memory; the render may have been slow.")


@dataclass
class SpillWatch:
    """The spill check over one render launch, fed sample by sample by the launch's ``VramTrace``."""
    reference_mb: Optional[int]     # the gate's result shared_peak_mb; None: a pilot, or no reference
    used_at_gate_mb: Optional[int]  # the card's used in the fresh gate's reading
    margin_mb: int
    job_id: object = None           # for the log line only
    samples: int = 0                # samples that carried the job's own shared figure on its card
    shared_peak_mb: Optional[int] = None
    others_peak_mb: Optional[int] = None
    run: int = 0                    # consecutive over samples so far
    run_contention: bool = False    # an over sample of the current run was contention
    spilled_seen: bool = False
    contention_seen: bool = False
    full_card: Optional[Tuple[int, int]] = None  # (used, total) MB: the fullest over the gate's line, unmeasured

    @property
    def active(self) -> bool:
        return self.reference_mb is not None and self.used_at_gate_mb is not None

    def missing(self) -> None:
        """A sample without per-pid attribution of the card: no figure, and the run of over samples breaks."""
        self.run, self.run_contention = 0, False

    def unmeasured(self, card_used: int, card_total: int) -> None:
        """A sample whose source asked per process but has no shared figure for the launch's card."""
        if usable_mb(card_total, card_used) < 0 and (self.full_card is None or card_used > self.full_card[0]):
            self.full_card = (card_used, card_total)

    def observe(self, own_shared: Optional[int], own_dedicated: int, card_used: int) -> None:
        """One attributed sample of the launch's card (``own_shared`` None: no shared figure for it).

        ``own_dedicated``: what the job held when the card was read (``VramTrace._held``).
        """
        others = max(0, card_used - own_dedicated)
        if own_dedicated:  # none of its processes listed: not started on the card yet, or ending while its memory is freed
            self.others_peak_mb = max(self.others_peak_mb or 0, others)
        if own_shared is None:
            self.missing()
            return
        self.samples += 1
        self.shared_peak_mb = max(self.shared_peak_mb or 0, own_shared)
        if not self.active or own_shared <= self.reference_mb + self.margin_mb:
            self.missing()
            return
        self.run += 1
        self.run_contention = self.run_contention or others > self.used_at_gate_mb + self.margin_mb
        if self.run < OVER_SAMPLES:
            return
        if not self.spilled_seen:
            logger.warning("Unreal job %s spills into shared memory: its own shared usage %s MB is over the reference "
                           "%s MB + %s MB margin (others on the card %s MB, %s MB at the gate); the job runs on.",
                           self.job_id, own_shared, self.reference_mb, self.margin_mb, others, self.used_at_gate_mb)
        self.spilled_seen = True
        self.contention_seen = self.contention_seen or self.run_contention

    @property
    def spilled(self) -> Optional[bool]:
        return None if not self.active or self.samples == 0 else self.spilled_seen

    @property
    def cause(self) -> Optional[str]:
        if self.spilled is not True:
            return None
        return CONTENTION if self.contention_seen else SELF


@dataclass(frozen=True)
class Spill:
    """A job's spill outcome over its render launches (the memory report and the summary)."""
    spilled: Optional[bool] = None
    cause: Optional[str] = None
    shared_peak_mb: Optional[int] = None
    reference_mb: Optional[int] = None
    others_peak_mb: Optional[int] = None


def watch_for(gate, job_id) -> Callable[[], SpillWatch]:
    """A new ``SpillWatch`` per render launch, from the gate's result and the card's used at the gate."""
    result = getattr(gate, 'result', None)
    reference = result.shared_peak_mb if result is not None else None
    used_at_gate = getattr(gate, 'used_mb', None)
    margin = config_unreal.SPILL_MARGIN_MB  # read at call time (tests and the env override)
    return lambda: SpillWatch(reference_mb=reference, used_at_gate_mb=used_at_gate, margin_mb=margin, job_id=job_id)


def render_watches(runs) -> List[SpillWatch]:
    """The watches of the render launches in ``runs`` (``PhaseRun`` list), in launch order."""
    watches = [getattr(run.outcome.vram, 'spill', None) for run in runs if run.phase == 'render']
    return [watch for watch in watches if watch is not None]


def _largest(values) -> Optional[int]:
    values = [value for value in values if value is not None]
    return max(values) if values else None


def _filled_the_card(runs) -> bool:
    """#782: the last render launch ended because the card's own memory ran out, and no other program had filled it."""
    renders = [run for run in runs if run.phase == 'render']
    watch = getattr(renders[-1].outcome.vram, 'spill', None) if renders else None
    if watch is None or not getattr(renders[-1], 'memory_ran_out', False):
        return False
    if watch.used_at_gate_mb is None or watch.others_peak_mb is None:
        return False
    return watch.others_peak_mb <= watch.used_at_gate_mb + config_unreal.PILOT_OTHERS_MARGIN_MB  # read at call time


def outcome(runs) -> Spill:
    """The spill check over every render launch: spilled if any launch spilled or the last one filled the card
    (``_filled_the_card``), False if any said no, else None."""
    watches = render_watches(runs)
    states = [watch.spilled for watch in watches]
    spilled = True if True in states or _filled_the_card(runs) else False if False in states else None
    cause = None
    if spilled:
        cause = CONTENTION if any(watch.cause == CONTENTION for watch in watches) else SELF
    return Spill(spilled=spilled, cause=cause, shared_peak_mb=_largest(w.shared_peak_mb for w in watches),
                 reference_mb=watches[0].reference_mb if watches else None,
                 others_peak_mb=_largest(w.others_peak_mb for w in watches))


def card_full_warnings(runs) -> List[str]:
    """One warning when a render launch without any shared figure filled its card (UL-MEM-2)."""
    full = [watch.full_card for watch in render_watches(runs) if watch.full_card is not None and watch.samples == 0]
    return [CARD_FULL_WARNING.format(used=max(full)[0], total=max(full)[1])] if full else []


def shared_peak(runs) -> Optional[int]:
    """A pilot's ``shared_peak_mb``: its own largest shared usage on the card over its **last** render launch.

    The last render launch is the one whose log, CSV capture and driver the pilot reports (``pilot_flow``); an
    earlier launch of a render retry was cut short and its figures are not the pilot's. ``None`` without one.
    """
    renders = [run for run in runs if run.phase == 'render']
    watch = getattr(renders[-1].outcome.vram, 'spill', None) if renders else None
    return watch.shared_peak_mb if watch is not None else None


def _value(value) -> object:
    return '' if value is None else value


def summary_values(runs) -> Dict[str, object]:
    """FR-MT-S-2's summary keys (``''`` when unknown; ``spilled`` is 1, 0 or '')."""
    spill = outcome(runs)
    return {'spilled': '' if spill.spilled is None else (1 if spill.spilled else 0),
            'spill_cause': _value(spill.cause), 'spill_shared_peak_mb': _value(spill.shared_peak_mb),
            'spill_reference_mb': _value(spill.reference_mb), 'spill_others_peak_mb': _value(spill.others_peak_mb)}
