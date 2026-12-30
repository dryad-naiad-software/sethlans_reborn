# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Phase outcome checks (Unreal foundation FR-UE-8, FR-UE-9, FR-UE-10,
FR-UE-12, FR-UE-13, FR-UE-15; S1, S3).

* ``check_prep`` / ``check_warmup``: the phase counts as successful on exit
  0 (warm-up: also its ``[Warm] done, quitting`` line) or after a forced
  quit that followed the success marker (``exited_after_grace``).
* ``check_render``: the whole log is scanned to EOF after exit
  confirmation (cancellations can follow the clean exit's line).
  ``retry`` is set for ``compilation_cancelled > 0`` or a forced quit
  (FR-UE-10); otherwise the FR-UE-13 rules apply: exit 0 and ``exited``,
  ``mrq_executor_finished == expected_jobs``, ``exit_status_zero >= 1`` and
  no fatal hit.
* ``check_range`` (a piece, FR-SW-8): ``check_render`` with one MRQ job,
  but a non-zero exit (or an end on the critical-error line) is accepted
  when every frame exists, MRQ finished its job, nothing was cancelled and
  the only fatal hit is ``critical_error`` with UE's ``NumberOfLoadsInFlight``
  assertion in the log (U-7); the check carries ``accepted_exit``.

A start whose graphics card stopped answering (``card_report``) fails with
``CardStopped``, before every other rule but that exception.
"""
from dataclasses import dataclass
from typing import Callable, Optional

from sethlans_worker_agent.unreal_executor import log_validation
from sethlans_worker_agent.unreal_executor.outcomes import CardStopped, JobFailure

RETRY_CANCELLED = ("Unreal render had {n} cancelled kernel compilations after warm-up retry "
                   "(see render.2.log).")
RETRY_QUIT = ("Unreal did not exit within {grace} s after the render finished, twice; cancelled compilations "
              "cannot be ruled out (see render.2.log).")
CARD_STOPPED = "Unreal {phase} {ended}. The graphics card stopped answering (driver report: {fault})."
ENDED = {'hang': 'hung', 'timeout': 'timed out'}  # any other end: 'ended early'
WARMUP = 'warm-up'
LOADS_IN_FLIGHT = 'loads_in_flight_assert'
ACCEPTED_WARNING = "Unreal exited {code} on its NumberOfLoadsInFlight assertion after every frame was written; frames kept."


def _warmup_limit(outcome) -> str:
    """#818: the limit is all that ends a wait for Unreal's own preparation, so say what it waited for."""
    step = f" The last step in its log: {outcome.last_step.rstrip(' .')}." if outcome.last_step else ''
    return f"{step} The worker setting warmup_timeout_seconds sets this limit."


def _failure_text(phase: str, outcome) -> str:
    if outcome.reason == 'fatal':
        if outcome.fatal_rule == log_validation.LOG_FLOOD:
            return outcome.detail or f"Unreal {phase} log flood."
        return f"Unreal {phase} hit a fatal log line ({outcome.fatal_rule}): {outcome.detail[:300]}"
    if outcome.reason == 'timeout':
        text = f"Unreal {phase} timed out after {int(outcome.wall_s)} s."
        return text + _warmup_limit(outcome) if phase == WARMUP else text
    if outcome.reason == 'hang':
        return f"Unreal {phase} hung ({outcome.detail})."
    return f"Unreal {phase} failed (exit code {outcome.exit_code}, {outcome.reason})."


def _failure(phase: str, outcome) -> JobFailure:
    if outcome.card_report:  # #756, #783: the card's fault, not the project's
        return CardStopped(CARD_STOPPED.format(phase=phase, ended=ENDED.get(outcome.reason, 'ended early'),
                                               fault=outcome.card_report))
    return JobFailure(_failure_text(phase, outcome))


def phase_ok(outcome) -> bool:
    """Exit 0, or a forced quit after the success marker (prep, warm-up)."""
    if outcome.reason == 'exited_after_grace':
        return True
    return outcome.reason == 'exited' and outcome.exit_code == 0


def check_prep(outcome) -> None:
    """Raise ``JobFailure`` unless the prep exited successfully (the result is checked separately)."""
    if outcome.reason == 'exited' and outcome.exit_code not in (0, None):
        return  # the commandlet returns -1 when the script raised: the result file carries the error
    if not phase_ok(outcome):
        raise _failure('prep pass', outcome)


def check_warmup(outcome) -> None:
    if outcome.card_report:
        raise _failure(WARMUP, outcome)
    if outcome.reason == 'exited' and outcome.exit_code == 0 and not outcome.success_marker_seen:
        raise JobFailure("Unreal warm-up exited without its '[Warm] done, quitting' line.")
    if not phase_ok(outcome):
        raise _failure(WARMUP, outcome)


@dataclass
class RenderCheck:
    scan: log_validation.LogScan
    retry: str = ''        # '' | 'cancelled' | 'quit_forced'
    cancelled: int = 0
    accepted: bool = False
    accepted_exit: Optional[int] = None  # FR-SW-8: the exit code accepted on the loads-in-flight assertion


def _scan(outcome, log_path, max_bytes: Optional[int]) -> log_validation.LogScan:
    if outcome.card_report or outcome.reason not in ('exited', 'exited_after_grace'):
        raise _failure('render', outcome)
    try:
        scan = log_validation.scan_log(log_path, max_bytes=max_bytes)
    except OSError as exc:
        raise JobFailure(f"Unreal render log could not be read ({type(exc).__name__}).") from exc
    if scan.oversized:
        raise JobFailure("Unreal render log grew past the size limit (log flood).")
    fatal = scan.fatal_hits()
    if fatal:
        raise JobFailure(f"Unreal render hit a fatal log line ({fatal[0]}).")
    return scan


def check_render(outcome, log_path, expected_jobs: int, max_bytes: Optional[int] = None) -> RenderCheck:
    """FR-UE-10/13 on one render attempt; raises ``JobFailure`` for a non-retryable failure."""
    scan = _scan(outcome, log_path, max_bytes)
    check = RenderCheck(scan=scan, cancelled=scan.count('compilation_cancelled'))
    if check.cancelled:
        check.retry = 'cancelled'
        return check
    if outcome.reason == 'exited_after_grace':
        check.retry = 'quit_forced'
        return check
    if outcome.exit_code != 0:
        raise JobFailure(f"Unreal render failed (exit code {outcome.exit_code}).")
    jobs = scan.executor_jobs()
    if jobs != expected_jobs:
        raise JobFailure(f"Movie Render Queue finished {jobs} jobs; expected {expected_jobs}.")
    if scan.count('exit_status_zero') < 1:
        raise JobFailure("Unreal render did not request a clean exit (no exit with return code 0 in its log).")
    return check


def _accepted(outcome, log_path, max_bytes: Optional[int], frames_complete: Callable[[], bool]) -> Optional[RenderCheck]:
    """FR-SW-8's one exception, or None when it does not apply (the normal rules then decide)."""
    crashed = outcome.reason == 'fatal' and outcome.fatal_rule == 'critical_error'
    if not crashed and not (outcome.reason == 'exited' and outcome.exit_code not in (0, None)):
        return None
    try:
        scan = log_validation.scan_log(log_path, max_bytes=max_bytes)
    except OSError:
        return None
    if scan.oversized or scan.count('compilation_cancelled') or not scan.count(LOADS_IN_FLIGHT) \
            or not set(scan.fatal_hits()) <= {'critical_error'} or scan.executor_jobs() != 1 or not frames_complete():
        return None
    return RenderCheck(scan=scan, accepted=True, accepted_exit=outcome.exit_code)


def check_range(outcome, log_path, frames_complete: Callable[[], bool], max_bytes: Optional[int] = None) -> RenderCheck:
    """FR-SW-8 on one render attempt of a piece; raises ``JobFailure`` for a non-retryable failure."""
    accepted = _accepted(outcome, log_path, max_bytes, frames_complete)
    return accepted if accepted is not None else check_render(outcome, log_path, 1, max_bytes)


def retry_failure(check: RenderCheck, quit_grace_s: float) -> JobFailure:
    """The ERROR text when the FR-UE-10 retry needed a retry again."""
    if check.retry == 'cancelled':
        return JobFailure(RETRY_CANCELLED.format(n=check.cancelled))
    return JobFailure(RETRY_QUIT.format(grace=int(quit_grace_s)))
