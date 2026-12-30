# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Inputs and outputs of the UE process runner (Unreal foundation FR-UE-11).

``RunSpec`` describes one UE launch; ``RunOutcome`` is what
``process_runner.run`` returns. ``reason`` is one of ``REASONS``:

* ``exited``: the root exited by itself;
* ``exited_after_grace``: the phase's success marker was seen and the
  root had not exited ``quit_grace_s`` later (or a log flood followed the
  marker), so the Job Object was terminated (``quit_forced``);
* ``canceled`` / ``shutdown`` / ``reassigned``: the cancel cause;
* ``timeout``: the wall timeout;
* ``hang``: no new tailed bytes for ``hang_s`` **and** under
  ``HANG_CPU_SECONDS`` of tree CPU over the last ``HANG_CPU_WINDOW_SECONDS``
  (an idle UE uses about 0.9 CPU-s per minute, S3; comparing 5 CPU-s with a
  900 s window could never fire); or silent for a minute or more, when the
  system's log says that the card stopped answering (``card_report``, #756, #842:
  see ``silence_watch``);
* ``fatal``: a fatal log rule (``fatal_rule``; ``log_flood`` included);
* ``local_conflict``: a per-tick check (``tick_check``, e.g. the farm
  zenserver's loopback rule, FR-UE-26) asked to end the phase;
* ``main_memory_low``: two Unreal jobs run and this is the younger one, with the
  computer's main memory low for seconds (``memory_watch``, #803);
* ``adapter_mismatch``: the log named another D3D12 adapter than
  ``expected_adapter`` (``adapter_log``, FR-CU-3). ``adapter_chosen`` and
  ``adapter_found`` report the adapter lines of every launch that has one.
"""
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Dict, FrozenSet, Optional, Pattern, Tuple

from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.unreal_executor.command import UeLaunch
from sethlans_worker_agent.unreal_executor.log_validation import CLEAN_EXIT, LogRule

MAIN_MEMORY_LOW = 'main_memory_low'  # also the reason of the release (#803)
REASONS = ('exited', 'exited_after_grace', 'canceled', 'shutdown', 'reassigned', 'timeout', 'hang', 'fatal',
           'local_conflict', 'adapter_mismatch', MAIN_MEMORY_LOW)
CANCEL_CAUSES = ('canceled', 'shutdown', 'reassigned')
HANG_CPU_SECONDS = 5.0           # tree CPU below this over HANG_CPU_WINDOW_SECONDS ... (S1, S3)
HANG_CPU_WINDOW_SECONDS = 60.0   # ... once the log has been silent for hang_s (0.9 CPU-s/min idle)
TICK_SECONDS = 2.0               # monitor interval (FR-UE-11)
VRAM_TICK_SECONDS = 1.0          # while sampling GPU memory: at least every 2 s (FR-WD-10)
VRAM_SAMPLE_TIMEOUT_S = 1.5      # each sample's fresh() wait (Conc R3-L6), relative to the sampler's clock
EXIT_WAIT_SECONDS = 30.0         # wait for ActiveProcesses == 0 after termination
FLOOD_WINDOW_SECONDS = 60.0
MB = 1024 * 1024

# Success markers (FR-UE-9, FR-UE-11, S3).
WARMUP_SUCCESS = re.compile(r'\[Warm\] done, quitting')
RENDER_SUCCESS = re.compile(CLEAN_EXIT)
# What a warm-up was doing: its script's own lines, and Unreal's while it finishes meshes or textures (#818).
WARMUP_STEP = re.compile(r'\[Warm\] .+|Waiting for .+ to be ready \d+/\d+.*')

UNCONFINED_MESSAGE = "Could not place Unreal in a Windows Job Object; refusing to run unconfined."
# FR-UE-11 survivors: execute() retains the reservation, disables Unreal and fails the job with these.
SURVIVORS_DISABLED_REASON = "orphaned Unreal processes"
SURVIVORS_MESSAGE = "Unreal processes did not exit; Unreal disabled on this worker until restart."


class UnconfinedLaunchError(RuntimeError):
    """FR-UE-11 fail-closed: the process could not be put in a Job Object (it was killed)."""


@dataclass(frozen=True)
class RunSpec:
    launch: UeLaunch
    log_path: Path
    stdout_path: Path
    ledger_path: Path
    timeout_s: float
    hang_s: float
    quit_grace_s: float
    log_max_bytes: int
    log_flood_bytes_per_min: int
    fatal_rules: Tuple[LogRule, ...] = ()
    count_rules: Tuple[LogRule, ...] = ()
    success_marker: Optional[Pattern] = None        # a log line (warm-up, render)
    success_check: Optional[Callable[[], bool]] = None  # e.g. the prep result file reads ok: true
    cancel: Optional[Callable[[], Optional[str]]] = None  # 'canceled' | 'shutdown' | 'reassigned' | None
    shutdown_event: Optional[threading.Event] = None
    excluded_images: frozenset = frozenset()          # normcase-d zenserver image paths (hang CPU)
    vram_sample: Optional[Callable[[float], object]] = None  # timeout_s -> GpuMemoryReading | None
    tick_check: Optional[Callable[[], Optional[str]]] = None  # returns a reason to end the phase
    vram_baseline: Optional[Dict[int, int]] = None    # per-GPU used_mb before the launch
    expected_adapter: Optional[int] = None            # -graphicsadapter=N of a warm-up or render (FR-CU-3)
    expected_ids: Optional[Tuple] = None              # (vendor, device, revision) of the chosen card
    ram_target: Optional[object] = None               # runner_ram.RamTarget: publish to the RAM ledger (FR-PC-RAM-2)
    first_output_dir: Optional[Path] = None           # a render's output folder: the job's card figures from its
    #                                                   first file on (FR-PC-ATT-2)
    on_first_output: Optional[Callable[[], None]] = None  # called once at that first file: the start-up is over
    #                                                   (FR-PC-SU-1)
    spill: Optional[object] = None                    # a render launch's spill.SpillWatch
    card_watch: Optional[object] = None               # Linux: card_watch.CardWatch of a warm-up or render
    memory_watch: Optional[object] = None             # memory_watch.MemoryWatch: the younger of two jobs (#803)
    card_key: Optional[str] = None                    # the card of a warm-up or render (silence_watch, #756)

    @property
    def phase(self) -> str:
        return self.launch.phase


@dataclass
class VramTrace:
    """GPU memory over one phase (FR-UE-11 VRAM peak; FR-UE-25 inputs)."""
    samples: int = 0
    max_used: Dict[int, int] = field(default_factory=dict)
    min_used: Dict[int, int] = field(default_factory=dict)
    total: Dict[int, int] = field(default_factory=dict)
    max_sethlans: Dict[int, int] = field(default_factory=dict)  # largest attributed sethlans_used_mb per GPU
    max_gap_s: float = 0.0
    last_sample_at: Optional[float] = None
    # The launch's own Job Object members (FR-PC-ATT-2), from the reading's per-pid map:
    max_job: Dict[int, int] = field(default_factory=dict)  # their largest MiB per GPU of the reading
    job_peak_mb: Optional[int] = None         # on the launch's card, from the first output file on
    job_other_cards_mb: Optional[int] = None  # the largest on any other card, from the first output file on
    job_unknown: bool = False                 # a sample in that window could not be attributed
    job_others_unknown: bool = False          # one in that window has no figure for another card it asked for
    last_job: Dict[int, int] = field(default_factory=dict)  # their MiB per GPU in the last attributed sample
    # Other programs' use of the launch's card: card used minus the members' own MiB on it (``_held``), the largest
    # per GPU over the attributed samples of the whole launch (per-machine memory test), without those of its end
    # (``_ended``).
    max_others: Dict[int, int] = field(default_factory=dict)
    # other programs' use at the sample that set ``max_used`` (the smaller on a tie); absent when that sample
    # could not be split by process or is one of the end. ``pilot_others`` uses it: a card peak already holds
    # this much of theirs.
    others_at_max: Dict[int, int] = field(default_factory=dict)
    # FR-MT-S-2: a render launch's spill.SpillWatch, fed every attributed sample of the launch's card.
    spill: Optional[object] = None

    def add(self, reading, own_pids: Optional[FrozenSet[int]] = None, window: bool = False) -> None:
        """Add one reading, timed by its own ``taken_at``; a reading already added is skipped.

        ``own_pids``: the launch's members at this tick (``None``: no per-job attribution); ``window``: the
        render has written its first output file. A missing reading (``None``, also a reading cut to a card
        it lacks) and a tick without attribution break the spill watch's run of over samples; a repeated
        reading is no new sample, so it neither advances nor breaks it.
        """
        if reading is None:
            self._spill_gap()
            return
        if reading.taken_at == self.last_sample_at:
            return
        if self.last_sample_at is not None:
            self.max_gap_s = max(self.max_gap_s, reading.taken_at - self.last_sample_at)
        self.last_sample_at = reading.taken_at
        self.samples += 1
        for gpu in reading.gpus:
            if gpu.used_mb > self.max_used.get(gpu.index, -1):
                self.others_at_max.pop(gpu.index, None)  # a new peak sample: the old figure is not its own
            self.max_used[gpu.index] = max(self.max_used.get(gpu.index, gpu.used_mb), gpu.used_mb)
            self.min_used[gpu.index] = min(self.min_used.get(gpu.index, gpu.used_mb), gpu.used_mb)
            self.total[gpu.index] = gpu.total_mb
            ours = getattr(gpu, 'sethlans_used_mb', None)
            if ours is not None:
                self.max_sethlans[gpu.index] = max(self.max_sethlans.get(gpu.index, 0), ours)
        self._unmeasured_spill(reading)
        if own_pids is not None:
            self._attribute(reading, own_pids, window)
        else:
            self._spill_gap()

    def _unmeasured_spill(self, reading) -> None:
        """The launch's card on a source that asked per process but cannot tell what spilled (UL-MEM-2)."""
        if self.spill is None or getattr(reading, 'asked', None) is None or len(reading.gpus) != 1:
            return
        gpu = reading.gpus[0]
        if gpu.card_key not in (reading.per_pid_shared or {}):
            self.spill.unmeasured(gpu.used_mb, gpu.total_mb)

    def _spill_gap(self) -> None:
        if self.spill is not None:
            self.spill.missing()

    def _attribute(self, reading, own_pids: FrozenSet[int], window: bool) -> None:
        """The members' MiB per card; ``per_pid`` holds every card of the machine, ``gpus`` the launch's own."""
        per_pid = reading.per_pid
        mine = {key_address(gpu.card_key): gpu.index for gpu in reading.gpus}
        card_used = {gpu.index: gpu.used_mb for gpu in reading.gpus}
        if per_pid is None or not set(mine) <= {key_address(key) for key in per_pid}:
            self.job_unknown = self.job_unknown or window
            self._spill_gap()
            return
        for key, by_pid in per_pid.items():
            used = sum(mib for pid, mib in by_pid.items() if pid in own_pids)
            index = mine.get(key_address(key))
            if index is not None:
                self.max_job[index] = max(self.max_job.get(index, 0), used)
                held = self._held(reading, index, used)
                if not self._ended(reading, index, used):
                    self._others(index, card_used[index], max(0, card_used[index] - held))
                if self.spill is not None and len(mine) == 1:
                    self.spill.observe(_own(reading.per_pid_shared, key, own_pids), held, card_used[index])
                if window:
                    self.job_peak_mb = max(self.job_peak_mb or 0, used)
            elif window:
                self.job_other_cards_mb = max(self.job_other_cards_mb or 0, used)
        if window:
            self._other_cards(reading)

    def _held(self, reading, index: int, used: int) -> int:
        """What the members held when the card was read; ``used`` where both are read at once, and for 0 (#791).

        A source that asks per process on its own (``asked``) reads the card first, so memory freed in between is
        still in the card's figure: the sample before tells what they held, when that is more. Another program is
        under-read by what they freed since then at most, so it shows once they free nothing between two samples.
        """
        last, self.last_job[index] = self.last_job.get(index, 0), used
        return max(used, last) if used and getattr(reading, 'asked', None) is not None else used

    def _ended(self, reading, index: int, used: int) -> bool:
        """The members held memory on the card and hold none now, on a source that asks per process on its own (#789).

        Such a source (``asked``) reads the card first: a launch that ends before its processes are read leaves a
        card that still holds its memory, which would all count as other programs' use. Before the launch holds
        any memory every sample counts, so a program that fills the card first is still seen.
        A program that takes the card after Unreal has let go of it is not noticed; its memory then counts as
        Unreal's.
        """
        return getattr(reading, 'asked', None) is not None and not used and self.max_job.get(index, 0) > 0

    def _others(self, index: int, card_used: int, others: int) -> None:
        self.max_others[index] = max(self.max_others.get(index, 0), others)
        if card_used == self.max_used.get(index):  # this sample is (or ties) the card's peak
            self.others_at_max[index] = min(self.others_at_max.get(index, others), others)

    def _other_cards(self, reading) -> None:
        """The other cards of an attributed sample in the window: unknown when one that was asked for is missing."""
        asked = getattr(reading, 'asked', None)
        read = {key_address(key) for key in reading.per_pid}
        if asked is not None and not {key_address(key) for key in asked.keys} <= read:
            self.job_others_unknown = True
        elif self.job_other_cards_mb is None:
            self.job_other_cards_mb = 0  # no other card on the machine

    def peak_over(self, baseline: Dict[int, int]) -> Optional[int]:
        """Largest ``max_used - baseline`` over GPUs (at least 0), or None without samples."""
        if not self.max_used:
            return None
        return max(max(0, used - baseline.get(index, 0)) for index, used in self.max_used.items())


def _own(per_pid_shared, key, own_pids: FrozenSet[int]) -> Optional[int]:
    """The members' shared MiB on the card ``key``, or None when the reading has no shared figure for it."""
    address = key_address(key)
    for other, by_pid in (per_pid_shared or {}).items():
        if key_address(other) == address:
            return sum(mib for pid, mib in by_pid.items() if pid in own_pids)
    return None


@dataclass
class RunOutcome:
    exit_code: Optional[int]
    reason: str
    rule_counts: Dict[str, int]
    wall_s: float
    survivors: Tuple[Tuple[int, str], ...]
    vram_peak_mb: Optional[int] = None
    phase: str = ''
    success_marker_seen: bool = False
    quit_forced: bool = False
    fatal_rule: str = ''
    detail: str = ''
    job_object: str = 'ok'
    vram: VramTrace = field(default_factory=VramTrace)
    adapter_chosen: Optional[int] = None   # the adapter number of the log (expected launches only)
    adapter_found: bool = False            # the log describes adapters
    adapter_problem: str = ''              # what the log chose instead of the expected card ('' when it matched)
    ram: Optional[object] = None           # runner_ram.PhaseRam, set after the exit is confirmed (FR-PC-RAM-2)
    card_report: str = ''                  # the driver's fault when the card stopped answering, e.g. 'Xid 109' (#756, #783)
    last_step: str = ''                    # the log's last WARMUP_STEP, for the message of a time-out
    started: float = 0.0                   # by the runner's clock (time.monotonic)
    pids: FrozenSet[int] = frozenset()     # every process the launch was seen with
    shader_workers: bool = False           # a ShaderCompileWorker was a member: the launch compiled shaders
