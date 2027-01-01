# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Turning a finished Unreal job into a ``RenderResult`` (Unreal foundation
FR-UE-13, FR-UE-16, FR-UE-17, FR-UE-25 "Report").

Runs **after** exit confirmation and the FR-PA-16 integrity check:

* success, normal job: an integrity failure discards the output; else the
  PNG is opened with ``fs_safe.open_output_file`` and uploaded **from that
  handle** (the bytes uploaded are the bytes checked), then deleted; the
  lifecycle reports ``DONE`` (``output_path=None``);
* success, pilot: ``pilot-result/``; 200 -> ``released=True``; 409/404 ->
  terminal, ``released=True``; 5xx after the retries -> ERROR logged, job
  left ``RENDERING`` (``released=True``); another 4xx -> ``ERROR`` with
  ``"Pilot result rejected by the manager: <detail>"``; a measured card
  without a card key is not reported (the manager could not match it):
  ``release/`` with ``local_conflict``, never a project failure (a
  backstop: the reserver already refuses such a pilot, FR-GU-10); likewise
  a measured card whose kind is not the job's ``unreal.card_kind`` (a
  backstop: the gate only picks a card of that kind, FR-MT-V-2). The body
  carries the card's kind and the driver version (FR-MT-V-3);
* success, sequence kinds: ``sequence_delivery`` (``shots``: ``shots-result/``,
  FR-SD-8; a piece: ``frames/`` per kept frame, then ``piece-result/``,
  FR-SW-10; an audio job: ``sound-result/``, FR-SA-6);
* failure -> ``ERROR`` (pilot: ``"Pilot render failed: <reason>"``);
* local conflict -> ``release/`` with its reason; share failure ->
  ``release/`` with ``share_unavailable`` and ``mark_unreachable``;
* ``canceled`` -> ``CANCELED``; ``shutdown`` -> ``release/`` with
  ``shutdown``, which the manager does not count as a failed try (#695),
  unless the job's own card stop is set too: then with
  ``worker_hardware_changed``, which counts, so a job that breaks its card
  is not handed back for ever; ``reassigned`` -> nothing reported;
* ``worker_hardware_changed`` (the card the job renders on was lost,
  changed or held, C-24 m) -> ``release/`` with ``worker_hardware_changed``
  (accepted by the manager from the same change on).

Every result is kept and sent again while the manager is away (``send``,
``keep_sending``, #897). The job keeps its card meanwhile: the files lie in the
working folder of its place, which the next job there would need, and no
job can be claimed from a manager that is away. A shutdown, cancel or
reassignment ends the wait and is delivered as that outcome. While the
manager's disk is full the wait is longer; then the job is released with
``manager_disk_full``. That release, and the one of a job ended for low main
memory, is sent again in the same way: neither is a failed try, but the job
left behind would be one.
"""
import logging
import os
from dataclasses import dataclass
from typing import Callable, Optional

from sethlans_worker_agent import keep_sending
from sethlans_worker_agent.api_conflict import JobNoLongerAssigned
from sethlans_worker_agent.blender_job_stop import WORKER_HARDWARE_CHANGED
from sethlans_worker_agent.blender_stop import MANAGER_DISK_FULL
from sethlans_worker_agent.executors.base import RenderResult
from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import pilot, sequence_delivery
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, pilot_message
from sethlans_worker_agent.unreal_executor.runner_types import MAIN_MEMORY_LOW

logger = logging.getLogger(__name__)

KEPT_RELEASES = (MAIN_MEMORY_LOW, MANAGER_DISK_FULL)  # uncounted, and not at a stop of the worker

INTEGRITY_MESSAGE = "The pristine project cache failed its integrity check after the render; output discarded."
UPLOAD_MESSAGE = "Unreal output upload failed."
FULL_MESSAGE = "the manager's disk had no room for its result"
HARDWARE_MESSAGE = "the graphics card it renders on can no longer be used"
NO_CARD_KEY_MESSAGE = ("the measured graphics card has no PCI address in this worker's GPU memory reading, so the "
                       "manager cannot match it; the pilot result is not sent and the job goes back to the queue.")
WRONG_KIND_MESSAGE = ("the measured graphics card ({found}) is not of the kind this memory test is for ({wanted}); the "
                      "pilot result is not sent and the job goes back to the queue.")


@dataclass
class Outcome:
    kind: str                 # success | error | release | share | cancel | survivors
    message: str = ''
    reason: str = ''          # release reason or cancel cause
    flow: object = None       # FlowResult on success
    failure_kind: str = MACHINE  # RT-12: what an ``error`` is, for the manager's retry rule


@dataclass
class DeliveryDeps:
    release_job: Callable[[int, str], bool]
    mark_unreachable: Callable[[str], None]
    upload: Callable                      # (job_id, handle, filename) -> bool
    report_pilot: Callable                # (job_id, body) -> PilotReport
    report_shots: Callable                # (job_id, body) -> PilotReport (shots-result/, FR-SD-8)
    upload_frame: Callable                # (job_id, frame, handle, filename) -> PilotReport (frames/, FR-SW-10)
    report_piece: Callable                # (job_id, body) -> PilotReport (piece-result/, FR-SW-10)
    upload_sound: Callable                # (job_id, handle, offset, skipped, render_s, summary, cause=) (FR-SA-6)
    was_shared: Callable[[int], bool] = lambda job_id: False  # capacity.was_shared (the pilot's shared_machine)
    report_memory: Optional[Callable] = None  # (job_id, body, attempts=) -> PilotReport (memory-report/, FR-MT-S-4)


def result(*, success=False, canceled=False, stdout='', error='', released=False, render_time=None,
           after_report=None, failure_kind=None) -> RenderResult:
    return RenderResult(success=success, was_canceled=canceled, was_yielded=False, stdout=stdout, stderr='',
                        error_message=error, output_path=None, thumbnail_path=None, yield_monitor=None,
                        grace_outcome=None, render_time_seconds=render_time, released=released,
                        after_report=after_report, failure_kind=failure_kind)


class Delivery:

    def __init__(self, params, deps: DeliveryDeps, summary, after_report: Optional[Callable[[], None]],
                 cause: Optional[Callable[[], str]] = None, card_stopped: Optional[Callable[[], bool]] = None):
        self.params, self.deps, self.summary, self.after = params, deps, summary, after_report
        self.cause = cause or (lambda: '')  # JobRun.cause: a piece's uploads stop on shutdown or cancel
        self.card_stopped = card_stopped or (lambda: False)  # JobRun.card_stopped: read when a shutdown is reported
        self.window = keep_sending.Window(params.job_id, lambda: bool(self.interrupted_by()))
        self.send = self.window.until_answered

    def interrupted_by(self) -> str:
        """The cause that stops the delivery of a finished result; a lost card does not, its files are on disk."""
        cause = self.cause()
        return '' if cause == WORKER_HARDWARE_CHANGED else cause

    def _text(self) -> str:
        return self.summary.text()

    def failed(self, message: str, prefix: bool = True, kind: str = MACHINE) -> RenderResult:
        if self.params.is_pilot and prefix:
            message = pilot_message(message)
        logger.error("Unreal job %s failed: %s", self.params.job_id, message)
        return result(stdout=self._text(), error=message, after_report=self.after, failure_kind=kind)

    def released(self, reason: str, message: str = '') -> RenderResult:
        if message:
            logger.warning("Unreal job %s released (%s): %s", self.params.job_id, reason, message)
        window = self.window if reason in KEPT_RELEASES else keep_sending.once(self.params.job_id)
        window.hand_back(lambda: self.deps.release_job(self.params.job_id, reason))
        return result(stdout=self._text(), released=True, after_report=self.after)

    def deliver(self, outcome: Outcome, integrity_ok: bool) -> RenderResult:
        kind = outcome.kind
        if kind == 'success':
            return self._finished(outcome.flow) if integrity_ok else self.failed(INTEGRITY_MESSAGE)
        if kind == 'release':
            return self.released(outcome.reason, outcome.message)
        if kind == 'share':
            self.deps.mark_unreachable(outcome.message)
            return self.released('share_unavailable', outcome.message)
        if kind == 'cancel':
            if outcome.reason == 'canceled':
                return result(canceled=True, stdout=self._text(), after_report=self.after)
            if outcome.reason == 'shutdown' and not self.card_stopped():
                return self.released('shutdown')
            if outcome.reason in ('shutdown', WORKER_HARDWARE_CHANGED):
                return self.released(WORKER_HARDWARE_CHANGED, HARDWARE_MESSAGE)
            logger.warning("Unreal job %s was reassigned; nothing is reported.", self.params.job_id)
            return result(released=True, stdout=self._text(), after_report=self.after)
        return self.failed(outcome.message, kind=outcome.failure_kind)

    def _finished(self, flow) -> RenderResult:
        try:
            return self._success(flow)
        except keep_sending.SendingStopped:
            return self.deliver(Outcome('cancel', reason=self.interrupted_by()), True)
        except keep_sending.ManagerFull:
            return self.released(MANAGER_DISK_FULL, FULL_MESSAGE)

    def _success(self, flow) -> RenderResult:
        if self.params.is_shots:
            return sequence_delivery.deliver_shots(self, flow)
        if self.params.is_piece:
            return sequence_delivery.deliver_piece(self, flow)
        if self.params.is_audio:
            return sequence_delivery.deliver_sound(self, flow)
        return self._pilot(flow) if self.params.is_pilot else self._upload(flow)

    def _upload(self, flow) -> RenderResult:
        path = flow.outputs[0]
        try:
            handle = fs_safe.open_output_file(path, path.parent)
        except OSError as exc:
            logger.error("The output of job %s failed the output safety checks: %s", self.params.job_id, exc)
            return self.failed(f"Unreal output failed the output safety checks ({type(exc).__name__}); not uploaded.")
        try:
            uploaded = self.send(lambda: self.deps.upload(self.params.job_id, handle, path.name))
        except JobNoLongerAssigned:
            logger.info("Job %s is no longer assigned to this worker; output discarded.", self.params.job_id)
            return result(released=True, stdout=self._text(), after_report=self.after)
        finally:
            handle.close()
        if not uploaded:
            return self.failed(UPLOAD_MESSAGE)
        try:
            os.remove(fs_safe.long_path(path))
        except OSError as exc:
            logger.warning("Could not delete the uploaded output %s: %s", path, exc)
        return result(success=True, stdout=self._text(), render_time=flow.render_time_seconds,
                      after_report=self.after)

    def _pilot(self, flow) -> RenderResult:
        from shared.unreal.validation import overrides_sha256
        gpu = flow.card  # the job's card, found by key (pilot.check_card); every trace holds it alone
        if gpu is None:
            return self.failed("the card of the measured peak is not in the GPU memory reading.")
        if gpu.card_key is None:  # backstop (the reserver refuses a keyless pilot): this worker's fault, requeue
            return self.released('local_conflict', NO_CARD_KEY_MESSAGE)
        if gpu.card_kind is None or gpu.card_kind != self.params.card_kind:  # backstop: the gate picks the kind
            return self.released('local_conflict', WRONG_KIND_MESSAGE.format(found=gpu.card_kind or 'no kind',
                                                                             wanted=self.params.card_kind))
        body = pilot.report_body(flow.metrics, gpu, prep_s=flow.prep_s, warmup_s=flow.warmup_s,
                                 render_s=flow.render_s, frames=len(flow.prep.pilot_frames),
                                 engine_build=self.params.engine_build, card_kind=gpu.card_kind,
                                 driver_version=flow.driver_version,
                                 overrides_sha256=overrides_sha256(dict(self.params.cvar_overrides)),
                                 summary=self._text(), game_overrides=flow.prep.game_overrides,
                                 texture_streaming=flow.texture_streaming or flow.prep.texture_streaming, ram=flow.ram,
                                 ram_process_commit_peak_mb=flow.ram_process_commit_peak_mb,
                                 shared_machine=bool(self.deps.was_shared(self.params.job_id)),  # read before
                                 shared_peak_mb=flow.shared_peak_mb,  # the pilot's own shared peak
                                 streaming_possible=flow.prep.streaming_possible)
        report = self.send(lambda: self.deps.report_pilot(self.params.job_id, body))
        if report.outcome == 'rejected':
            return self.failed(f"Pilot result rejected by the manager: {report.detail}"[:1000], prefix=False)
        if report.outcome == 'failed':
            logger.error("pilot-result/ for job %s failed after retries (%s); live reconciliation requeues it.",
                         self.params.job_id, report.detail or report.status_code)
        elif report.outcome == 'terminal':
            logger.info("pilot-result/ for job %s answered %s; nothing more is sent.", self.params.job_id,
                        report.status_code)
        else:
            logger.info("Pilot job %s measured: peak %s MB (%s), %s.", self.params.job_id, flow.metrics.peak_mb,
                        flow.metrics.peak_source, flow.metrics.verdict)
        return result(success=True, released=True, stdout=self._text(), after_report=self.after)
