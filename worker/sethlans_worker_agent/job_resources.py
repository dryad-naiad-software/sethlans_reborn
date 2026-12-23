# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Release of a job's resources (Unreal foundation FR-WX-4, FR-WX-7).

One place for the release rules shared by the claim path, the
thread-start failure path and the job lifecycle:

* **Order.** The renderer reservation is released *before* the capacity
  slot. While the slots are still marked full the poll thread does not
  poll, so it can never see free slots while the Unreal token is still
  held (Conc R2-L1).
* **Retained.** When the renderer reservation is retained
  (``retain_until_restart``), neither it nor the slot is released; the
  slots are moved to an owner key no job id can equal, so a later claim of
  the same job id cannot free them (Conc R2-M1).
* **Claim-scoped.** Slots are released by job id, so a release must
  never outlive its claim. Two guarantees keep it so: ``job_selection``
  never claims an id that is still in ``_unfinished_job_ids`` (no two
  live threads per id), and the lifecycle's outermost safety net skips
  the releases once the inner ``finally`` did them
  (``job_data['_resources_released']``). ``_active_jobs`` is popped only
  when the entry is the one this claim recorded (``_active_entry``).

Locks: ``WorkerCapacity._lock`` and ``_active_jobs_lock`` are taken one
after the other, never nested, in the documented order.
"""
import logging
from typing import Any, Dict, Optional

from sethlans_worker_agent import claim_generation, poll_wake

logger = logging.getLogger(__name__)

RESOURCES_RELEASED = '_resources_released'
ACTIVE_ENTRY = '_active_entry'


def release_reservations(job_id, renderer_reservation, capacity,
                         log_retained: bool = True) -> bool:
    """Release the renderer reservation, then the capacity slot.

    The slot is freed only when ``release()`` returns True (or there is no
    reservation); a retained reservation keeps both. Returns whether the
    slot was released. ``renderer_reservation`` and ``capacity`` may be None.
    """
    if renderer_reservation is not None and not renderer_reservation.release():
        if log_retained:
            logger.warning(
                "Job %s left processes behind; its renderer reservation and "
                "capacity slots stay held until the worker restarts.", job_id,
            )
        if capacity is not None:  # a later claim of the same id must not free them
            capacity.retain_slots(job_id)
        return False
    if capacity is not None:
        capacity.release_slot(job_id)
    from sethlans_worker_agent import unreal_bridge
    unreal_bridge.forget_blender_claim(job_id)  # a no-op unless a Blender claim was noted (FR-PC-RAM-5)
    return True


def release_and_wake(job_data, capacity, log_retained: bool = True) -> bool:
    """``release_reservations`` for a job's own thread; wakes the loop only on a real release (RP-3).

    A wake needs a reservation the job held, a capacity and a slot that was really freed: a retained
    reservation, a job that held nothing and a missing capacity wake nothing.
    """
    reservation = job_data.get('_reservation')
    released = release_reservations(
        job_data.get('id'), job_data.get('_renderer_reservation'), capacity, log_retained=log_retained)
    if released and reservation is not None and capacity is not None:
        poll_wake.wake()
    return released


def forget_job(job_data: Dict[str, Any], *, unfinished: bool) -> None:
    """Drop this claim's ``_active_jobs`` entry (and its unfinished id).

    The entry is popped only if it is the object this claim recorded; a
    job dict without ``_active_entry`` (not claimed through ``job_claim``)
    pops unconditionally, as before.
    """
    from sethlans_worker_agent import job_processor
    job_id = job_data.get('id')
    with job_processor._active_jobs_lock:
        current = job_processor._active_jobs.get(job_id)
        if ACTIVE_ENTRY not in job_data or current is job_data[ACTIVE_ENTRY]:
            job_processor._active_jobs.pop(job_id, None)
        if unfinished:
            job_processor._unfinished_job_ids.discard(job_id)


def release_after_job(job_data: Dict[str, Any]) -> None:
    """Outermost safety net of ``process_claimed_job`` (FR-WX-4).

    Repeats the releases only if the inner ``finally`` never ran (an
    exception before the lifecycle's inner ``try``), then pops this
    claim's ``_active_jobs`` entry and removes the id from
    ``_unfinished_job_ids`` (FR-RT-17), and the job's per-job stop entry
    (FR-CL-5). Never raises.
    """
    from sethlans_worker_agent import blender_stop, job_processor
    job_id = job_data.get('id')
    try:
        if not job_data.get(RESOURCES_RELEASED):
            release_and_wake(job_data, job_processor.get_worker_capacity(), log_retained=False)
    except Exception:  # noqa: BLE001 - safety net must not raise
        logger.exception("Safety-net release failed for job %s", job_id)
    finally:
        # Before forget_job: from then on the poll thread may claim the id again.
        claim_generation.forget(job_id, claim_generation.current(job_id))
        forget_job(job_data, unfinished=True)
        blender_stop.forget_card_stop(job_data)


def release_after_dispatch_failure(job_data: Dict[str, Any],
                                   capacity: Optional[Any]) -> None:
    """Undo a claim whose job thread could not start (FR-WX-7).

    Releases the renderer reservation, then the slot, the ``_active_jobs``
    entry and the ``_unfinished_job_ids`` entry. A job whose renderer
    supports release (Unreal) is handed back to the manager with reason
    ``dispatch_failed``; Blender jobs keep today's manager-side state.
    """
    from sethlans_worker_agent import blender_stop, executors
    job_id = job_data.get('id')
    release_reservations(job_id, job_data.get('_renderer_reservation'), capacity)
    job_data[RESOURCES_RELEASED] = True
    claim = claim_generation.current(job_id)
    forget_job(job_data, unfinished=True)
    blender_stop.forget_card_stop(job_data)
    if executors.supports_release(job_data.get('renderer')):
        _release_on_manager(job_id, 'dispatch_failed')
    claim_generation.forget(job_id, claim)  # after the release, which sends it


def _release_on_manager(job_id, reason: str) -> None:
    """POST ``jobs/{id}/release/`` through ``api_extras`` (FR-RT-11)."""
    try:
        from sethlans_worker_agent import api_extras
        api_extras.release_job(job_id, reason)
    except Exception:  # noqa: BLE001 - best effort; the reaper is the backstop
        logger.exception(
            "Could not release job %s to the manager (%s).", job_id, reason,
        )
