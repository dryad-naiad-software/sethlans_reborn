# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
UE process runner (Unreal foundation FR-UE-11; Conc H1, M4, M10, R2-M1).

``run(spec)`` launches one UE process and supervises it to the end:

* **Launch.** The FR-UE-27 environment is checked first (the runner
  refuses a UE process without the seven isolation variables or with
  another ``USERPROFILE``). ``Popen(list, shell=False, cwd=CACHE_DIR,
  stdout=<file>, stderr=STDOUT)``: no PIPE, so no pipe can deadlock.
  On Windows the process starts ``CREATE_SUSPENDED | CREATE_NO_WINDOW |
  CREATE_NEW_PROCESS_GROUP``, is assigned to a new kill-on-close Job
  Object, and only then resumed. A Job Object failure kills it and raises
  ``UnconfinedLaunchError`` (fail closed, ``job_object=failed``). Elsewhere
  ``process_start.popen`` ties it to the worker, in a session of its own.
* **Monitor** (every ``TICK_SECONDS``; every ``VRAM_TICK_SECONDS`` while
  sampling GPU memory): fatal rules and the D3D12 adapter rule on the tailed lines, the ledger, tree
  CPU, GPU memory samples, log flood, the success marker and quit grace,
  ``tick_check``, the cancel cause, ``shutdown_event``, the wall timeout
  and the hang rule.
* **Exit confirmation** runs in ``finally`` on every path (including an
  exception mid-monitor): terminate the Job Object, wait for
  ``ActiveProcesses == 0`` (30 s), wait the ``Popen`` (reap, 10 s), record
  the survivors, read the Job Object's memory peak, close it. It is idempotent, and
  ``RunnerRegistry.confirm_all`` (``runner_registry``) repeats it for any
  runner still open (``execute()``'s outermost ``finally``, FR-UE-2).
* **RAM and the job's own card memory** (render per card FR-PC-RAM-2,
  FR-PC-ATT-2): every tick sums the members' RAM (``runner_ram``) and
  publishes it to ``ram_ledger`` under ``spec.ram_target``; the GPU memory
  sample records the members' memory per card (``VramTrace``), a render's
  from its first output file on (``output_watch``). ``launch_started`` and
  ``launch_ended`` wrap the launch in ``try``/``finally``;
  ``RunOutcome.ram`` holds the launch's figures.

Everything runs in the caller's (job) thread, except the RAM figures of a
launch without a Job Object, which a daemon thread reads (``session_ram``).

**Contract for the executor.**

* ``run(spec, registry)``: ``registry`` is required; one ``RunnerRegistry``
  per ``execute()``.
* ``registry.confirm_all()`` is called only from the job thread's outermost
  ``finally`` (FR-UE-2), never from another thread.
* The reservation is **never** released (``reservation.release()``) before
  ``confirm_all()`` has returned: ``retain_until_restart()`` is a no-op on a
  reservation that was already released.
* Non-empty survivors (from ``RunOutcome.survivors`` or ``confirm_all``):
  ``reservation.retain_until_restart()``, then
  ``runtime.disable_until_restart(SURVIVORS_DISABLED_REASON)``, then
  ``JobWorkspace.finish(survivors=True)``; the job fails with
  ``SURVIVORS_MESSAGE``.
* ``tick_check``: a **fresh** ``zen_port.LoopbackWatch`` per phase.
* ``vram_sample``: ``phase_vram_sample(sampler)``.
"""
import logging
import subprocess  # nosec B404 - list-form, shell=False
import sys
import threading
import time
from typing import Callable, List, Optional, Tuple

import psutil

from sethlans_worker_agent.unreal_executor import process_session, process_start, process_tree, user_state
from sethlans_worker_agent.unreal_executor.job_object import JobObject, JobObjectError
from sethlans_worker_agent.unreal_executor.output_watch import FirstOutput
from sethlans_worker_agent.unreal_executor.phase_sampling import phase_vram_sample  # noqa: F401 - re-exported
from sethlans_worker_agent.unreal_executor.runner_monitor import LogTail, Members
from sethlans_worker_agent.unreal_executor.runner_ram import RunnerRam
from sethlans_worker_agent.unreal_executor.runner_registry import UNKNOWN_SURVIVOR, RunnerRegistry
from sethlans_worker_agent.unreal_executor.runner_state import MonitorState
from sethlans_worker_agent.unreal_executor.runner_types import (
    EXIT_WAIT_SECONDS, TICK_SECONDS, UNCONFINED_MESSAGE, VRAM_SAMPLE_TIMEOUT_S, VRAM_TICK_SECONDS, RunOutcome,
    RunSpec, UnconfinedLaunchError, VramTrace)
from sethlans_worker_agent.utils.process_scan import fresh_processes
from shared import process_mark

logger = logging.getLogger(__name__)

CREATE_SUSPENDED = 0x00000004
__all__ = ['ProcessRunner', 'RunnerRegistry', 'UNKNOWN_SURVIVOR', 'phase_vram_sample', 'run']


def _is_windows() -> bool:
    return sys.platform == 'win32'


class ProcessRunner:

    def __init__(self, spec: RunSpec, job_api=None, popen: Optional[Callable] = None,
                 clock: Callable[[], float] = time.monotonic, windows: Optional[bool] = None,
                 process_factory: Callable = psutil.Process, process_iter: Optional[Callable] = None,
                 exit_wait_s: float = EXIT_WAIT_SECONDS, ram_reader: Optional[Callable] = None,
                 start_mark: Callable = process_mark.start_mark):
        self.spec = spec
        self._exit_wait_s = exit_wait_s
        self._member_iter, self._process_iter = process_iter, process_iter or fresh_processes
        self._job_api = job_api
        self._clock = clock
        self._windows = _is_windows() if windows is None else windows
        self._popen = popen or (subprocess.Popen if self._windows else process_start.popen)
        self._start_mark = start_mark
        self._factory = process_factory
        self.proc = None
        self.job: Optional[JobObject] = None
        self._snapshot: List = []
        self._session: Optional[process_session.RootSession] = None  # POSIX only (issue #627)
        self._confirmed: Optional[Tuple[Tuple[int, str], ...]] = None
        self._lock = threading.Lock()  # leaf lock: confirm_exit may run from execute()'s finally
        self.vram = VramTrace(spill=spec.spill)  # a render launch watches spill-over (spill.SpillWatch)
        self.ram = RunnerRam(spec.ram_target, reader=ram_reader, phase=spec.phase)
        self._first_output = FirstOutput(spec.first_output_dir, on_seen=spec.on_first_output)

    # -- launch ---------------------------------------------------------
    def start(self) -> None:
        spec = self.spec
        user_state.check_isolated_env(spec.launch.env, spec.launch.profile)
        flags = 0
        if self._windows:
            flags = (CREATE_SUSPENDED | getattr(subprocess, 'CREATE_NO_WINDOW', 0)
                     | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0))
            try:
                self.job = JobObject.create(self._job_api)
            except JobObjectError as exc:
                raise UnconfinedLaunchError(UNCONFINED_MESSAGE) from exc
        logger.info("Launching Unreal (%s): %s", spec.phase, subprocess.list2cmdline(list(spec.launch.args)))
        with open(spec.stdout_path, 'wb') as stdout:
            kwargs = {'cwd': spec.launch.cwd, 'env': dict(spec.launch.env), 'stdout': stdout,
                      'stderr': subprocess.STDOUT, 'stdin': subprocess.DEVNULL, 'shell': False}
            if self._windows:
                kwargs['creationflags'] = flags
            self.proc = self._popen(list(spec.launch.args), **kwargs)
        if self._windows:
            self._confine()
        else:
            self._session = process_session.RootSession.note(self.proc.pid, self._factory)

    def _confine(self) -> None:
        try:
            self.job.assign(int(self.proc._handle))
        except (JobObjectError, AttributeError, TypeError, ValueError) as exc:
            logger.error("Job Object assignment failed: %s", exc)
            self._kill_unconfined()
            raise UnconfinedLaunchError(UNCONFINED_MESSAGE) from exc
        try:
            self._factory(self.proc.pid).resume()
        except (psutil.Error, OSError) as exc:
            logger.error("Could not resume the Unreal process: %s", exc)
            raise UnconfinedLaunchError(f"Could not resume the Unreal process ({type(exc).__name__}).") from exc

    def _kill_unconfined(self) -> None:
        try:
            self.proc.kill()
            self.proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            logger.exception("Could not kill the unconfined Unreal process.")
        job, self.job = self.job, None
        if job is not None:
            job.close()

    # -- monitor --------------------------------------------------------
    def monitor(self) -> RunOutcome:
        state = MonitorState(self.spec, self._clock())
        tail = LogTail(self.spec.log_path)
        members = Members(self.proc.pid, job=self.job, ledger_path=self.spec.ledger_path,
                          process_factory=self._factory, session=self._session, process_iter=self._member_iter,
                          start_mark=self._start_mark)
        interval = VRAM_TICK_SECONDS if self.spec.vram_sample else TICK_SECONDS
        next_tick = state.started
        try:
            reason = None
            while reason is None:
                now = self._clock()
                exited = self.proc.poll() is not None
                reason = state.lines(tail.read_new(), now)
                if reason is None and exited:
                    reason = 'exited'
                    break
                if reason is None:
                    reason = self._tick(state, members, now)
                if reason is None:
                    next_tick += interval  # fixed schedule: a slow tick does not stretch the cadence (Conc L4)
                    state.waiter.wait(max(0.0, next_tick - self._clock()))
            if reason != 'exited':
                self._terminate()
            if reason not in ('shutdown', 'fatal'):
                tail.drain(state.lines, self._clock)
        finally:
            tail.close()
        outcome = self._outcome(state, reason)
        outcome.shader_workers = members.shader_workers
        return outcome

    def _tick(self, state: MonitorState, members: Members, now: float) -> Optional[str]:
        procs = members.current()
        if not self._windows:
            self._snapshot = procs or self._snapshot
        members.write_ledger(procs)
        state.cpu.update(procs, now)
        known = self.job is not None or self._session is not None  # else a member could be missing from the list
        own = frozenset(members.listed) if known else None
        if self._session is not None:
            process_session.publish(self.proc.pid, own)
        self.ram.tick(self.job, members.listed, procs if self._session is not None else ())
        seen = self._first_output.seen(now)  # every tick: it also ends the claim's start-up (FR-PC-SU-1)
        if self.spec.vram_sample is not None:
            reading = self.spec.vram_sample(VRAM_SAMPLE_TIMEOUT_S)
            self.vram.add(reading, own, seen)
            if self.spec.card_watch is not None:  # still running after the reading, so it ran while it was taken
                on_another = state.card_sample(reading, own, running=self.proc.poll() is None, window=seen)
                if on_another:
                    return on_another
        return state.decide(now, own)

    def _terminate(self) -> None:
        if self.job is not None:
            try:
                self.job.terminate()
            except JobObjectError as exc:
                logger.error("TerminateJobObject failed: %s", exc)
        else:
            tree = process_tree.merged_snapshot(self.proc, self._factory, self._snapshot)
            self._snapshot = process_session.with_members(tree, self._session, self._process_iter)
            process_tree.kill_tree_fallback(self._snapshot, self.spec.excluded_images)

    def _outcome(self, state: MonitorState, reason: str) -> RunOutcome:
        baseline = self.spec.vram_baseline
        peak = self.vram.peak_over(baseline) if baseline is not None else None
        return RunOutcome(
            exit_code=self.proc.poll(), reason=reason, rule_counts=dict(state.scan.counts),
            wall_s=self._clock() - state.started, survivors=(), vram_peak_mb=peak,
            phase=self.spec.phase, success_marker_seen=state.marker_at is not None,
            quit_forced=reason == 'exited_after_grace', fatal_rule=state.fatal_rule, detail=state.detail,
            job_object='ok' if self.job is not None else 'none', vram=self.vram, card_report=state.card_report,
            started=state.started, last_step=state.last_step, pids=frozenset(state.pids | {self.proc.pid}),
            adapter_chosen=state.adapter.chosen, adapter_found=state.adapter.found, adapter_problem=state.adapter.problem)

    # -- exit confirmation ---------------------------------------------
    def _confirm(self) -> Tuple[Tuple[int, str], ...]:
        if self.proc is None:
            return ()
        if self.job is not None:
            return process_tree.confirm_job_exit(self.job, timeout_s=self._exit_wait_s, process_factory=self._factory)
        if self._windows:  # never confined (the launch was refused): the process was killed
            return () if self.proc.poll() is not None else ((int(self.proc.pid), 'unconfined process'),)
        snapshot = process_tree.merged_snapshot(self.proc, self._factory, self._snapshot)
        return process_tree.confirm_fallback_exit(snapshot, self.spec.excluded_images, timeout_s=self._exit_wait_s,
                                                  process_iter=self._process_iter, session=self._session,
                                                  root_pid=self.proc.pid)

    def confirm_exit(self) -> Tuple[Tuple[int, str], ...]:
        """Terminate and confirm exit; idempotent; returns the survivors."""
        with self._lock:
            if self._confirmed is not None:
                return self._confirmed
            survivors: Tuple[Tuple[int, str], ...] = UNKNOWN_SURVIVOR  # fail closed if _confirm raises
            try:
                survivors = self._confirm()
                if not survivors and self.proc is not None:  # the job count can read empty before the exit is signalled (#459)
                    survivors = process_tree.reap(self.proc, min(self._exit_wait_s, process_tree.REAP_WAIT_SECONDS))
            finally:
                job, self.job = self.job, None
                if job is not None:
                    try:
                        self.ram.read_peak(job)  # the tree exited; the peak lives until the handle closes
                    finally:
                        job.close()
                if self._session is not None:
                    process_session.forget(self.proc.pid)
                self._confirmed = survivors
            if survivors:
                logger.error("Unreal processes did not exit: %s", survivors)
            return survivors


def run(spec: RunSpec, registry: 'RunnerRegistry', **runner_kwargs) -> RunOutcome:
    """Launch, supervise and confirm the exit of one UE process (FR-UE-11)."""
    if registry is None:
        raise ValueError("process_runner.run needs the execute()'s RunnerRegistry")
    runner = ProcessRunner(spec, **runner_kwargs)
    registry.add(runner)
    runner.ram.launch_started()
    survivors = None
    try:
        try:
            runner.start()
            outcome = runner.monitor()
        finally:
            survivors = runner.confirm_exit()
    finally:
        runner.ram.launch_ended(tree_exited=survivors is not None and not survivors)
    outcome.survivors, outcome.ram = survivors, runner.ram.result()
    return outcome
