# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Guarded entry points from the Blender-era worker into Unreal code
(Unreal foundation FR-WX-1, Dom N-5; FR-WX-14).

``job_processor``, ``job_claim`` and ``system_monitor`` call Unreal code
only through this module. Nothing from ``unreal_executor``,
``unreal_share`` or ``project_archive`` is imported at module level here.
``project_archive`` is shared worker code since Blender scenes SC-WK-10:
``scene_cache`` imports its renderer-neutral modules directly, and they
never import ``unreal_executor``.
Each function wraps a function-local import plus the call in
``try/except Exception``; on failure it logs ERROR once per process (per
function) and returns a safe value, so it never raises into the poll
loop, the heartbeat or registration.
"""
import logging
import sys
import threading
from typing import List, Optional, Tuple

from sethlans_worker_agent import unreal_system

logger = logging.getLogger(__name__)

MAKE_NOT_CHECKED = ("the worker could not check whether Unreal works on this card, so the card takes no Unreal work. "
                    "The worker log says why.")

_failures_logged = set()
_failures_lock = threading.Lock()  # leaf lock


def _log_failure_once(name: str, exc: BaseException) -> None:
    with _failures_lock:
        if name in _failures_logged:
            return
        _failures_logged.add(name)
    logger.error(
        "Unreal support failed in %s (%s: %s); using the fallback value.",
        name, type(exc).__name__, exc,
    )


def _fallback_snapshot(exc: BaseException) -> dict:
    return {
        "schema": 1,
        "enabled": False,
        "system": unreal_system.current(),
        "disabled_reason": f"Unreal support failed to load: {type(exc).__name__}",
        "installs": [],
        "share": "",
        "share_reachable": False,
    }


def poll_params(can_take: bool) -> dict:
    """Extra poll parameters for Unreal jobs (FR-WD-9); fallback ``{}``.

    ``{}`` keeps the poll parameters byte-identical to a Blender-only
    worker's. ``can_take`` is ``can_take_unreal()`` (render per card
    FR-PC-CAP-5): Unreal is asked for while an Unreal card is free.
    """
    try:
        from sethlans_worker_agent.unreal_executor import capabilities
        return dict(capabilities.poll_params(can_take=can_take))
    except Exception as exc:
        _log_failure_once('poll_params', exc)
        return {}


def snapshot() -> dict:
    """``unreal_capabilities`` for registration and heartbeats (FR-WD-8)."""
    try:
        from sethlans_worker_agent.unreal_executor import capabilities
        return dict(capabilities.snapshot())
    except Exception as exc:
        _log_failure_once('snapshot', exc)
        return _fallback_snapshot(exc)


def gpu_memory_payload() -> Optional[dict]:
    """Heartbeat ``gpu_memory`` (FR-WD-8, FR-RT-16); ``None`` omits the key."""
    try:
        from sethlans_worker_agent.unreal_executor import capabilities
        payload = capabilities.gpu_memory_payload()
        return dict(payload) if payload is not None else None
    except Exception as exc:
        _log_failure_once('gpu_memory_payload', exc)
        return None


def share_note() -> str:
    """Why the Unreal project share cannot be used, for this worker's own page (UL-SH-4, UL-SH-7).

    It names no local folder: the page is also read from other computers. The
    module is looked up, never imported here: a worker without Unreal imports
    nothing. Fallback ``''``.
    """
    try:
        module = sys.modules.get('sethlans_worker_agent.unreal_share')
        return module.page_note() if module is not None else ''
    except Exception as exc:
        _log_failure_once('share_note', exc)
        return ''


def setting_note() -> str:
    """The setting that keeps Unreal off on this system, for this worker's own page (UL-CARD-6); looked up, fallback ``''``."""
    try:
        module = sys.modules.get('sethlans_worker_agent.unreal_executor.system_gate')
        return module.refused_setting() if module is not None else ''
    except Exception as exc:
        _log_failure_once('setting_note', exc)
        return ''


def page_notes() -> List[dict]:
    """What else this worker's own page says about Unreal (UL-ENG-2): ``[{"level", "text"}]``, fallback ``[]``.

    Nothing is imported for it before the first report to the manager has loaded the Unreal code.
    """
    try:
        if 'sethlans_worker_agent.unreal_executor.capabilities' not in sys.modules:
            return []
        from sethlans_worker_agent.unreal_executor import page_notes as page
        return page.notes()
    except Exception as exc:
        _log_failure_once('page_notes', exc)
        return []


def untested_make(card) -> str:
    """Why Unreal takes no work on the inventory ``card`` because of its make, or ``''`` (UL-CARD-3).

    Fallback ``MAKE_NOT_CHECKED``: a card nobody could judge takes no Unreal work. It is asked again each time."""
    try:
        from sethlans_worker_agent.unreal_executor import tested_makes
        return tested_makes.refusal(card)
    except Exception as exc:
        _log_failure_once('untested_make', exc)
        return MAKE_NOT_CHECKED


def startup() -> None:
    """Agent startup hook: run the Unreal startup checks once (FR-WD-6).

    No-op when Unreal is disabled (NF-6). The first heartbeat or poll
    would run them lazily otherwise; calling this before registration
    makes the first ``unreal_capabilities`` complete.
    """
    try:
        from sethlans_worker_agent.unreal_executor import capabilities
        capabilities.startup()
    except Exception as exc:
        _log_failure_once('startup', exc)


def unreal_cards_in_use() -> Tuple[Tuple[int, str], ...]:
    """``(job id, card key)`` of the card each running Unreal claim chose at its latest launch (C-24 m).

    One pair per claim (render per card FR-PC-SEL-3, -4), sorted; ``()`` when
    no Unreal job has chosen a card. The module is looked up, never imported
    here, so a worker that never ran Unreal imports nothing. Fallback ``()``.
    """
    try:
        module = sys.modules.get('sethlans_worker_agent.unreal_executor.adapter_choice')
        choices = module.all_current() if module is not None else ()
        return tuple(sorted((choice.job_id, choice.key) for choice in choices))
    except Exception as exc:
        _log_failure_once('unreal_cards_in_use', exc)
        return ()


def can_take_unreal() -> bool:
    """True when an Unreal job may be claimed now (render per card FR-PC-CAP-5); fallback ``False``.

    A free Unreal card in use (``cards.unreal_cards.current_keys`` from the
    cached card probe: no probe on the poll path), no Blender CPU job and
    no pending rebuild (``WorkerCapacity.can_take_unreal``); with the
    reading override set, no Unreal job holding a card (FR-PC-SEL-5,
    ``reserve_card.override_blocks``). The poll, the polling gate and the
    reserver's check 0 all use it. Takes the card store's lock, then
    ``WorkerCapacity._lock``, one after the other.
    """
    try:
        from sethlans_worker_agent import job_processor
        from sethlans_worker_agent.cards import unreal_cards
        capacity = job_processor.get_worker_capacity()
        if capacity is None or not capacity.can_take_unreal(unreal_cards.current_keys(cached_only=True)):
            return False
        from sethlans_worker_agent.unreal_executor import reserve_card
        return not reserve_card.override_blocks(capacity)
    except Exception as exc:
        _log_failure_once('can_take_unreal', exc)
        return False


def drift_check_allowed() -> bool:
    """False while any Unreal job holds a card (FR-WX-14, render per card FR-PC-CAP-6).

    The GPU drift check spawns a Blender ``detect_gpus.py`` subprocess
    that enumerates CUDA/OptiX devices on every card for 5-15 s; it must
    not run beside an Unreal render. Fallback ``True`` (today's behavior).
    Takes ``WorkerCapacity._lock`` briefly and nothing else.
    """
    try:
        from sethlans_worker_agent import job_processor
        capacity = job_processor.get_worker_capacity()
        return capacity is None or not capacity.has_unreal_job()
    except Exception as exc:
        _log_failure_once('drift_check_allowed', exc)
        return True


def note_blender_claim(job_id) -> None:
    """A Blender job was claimed: it counts ``unreal.ram_blender_mb`` for 300 s in the RAM gate (FR-PC-RAM-5).

    Fallback: nothing recorded (logged once).
    """
    try:
        from sethlans_worker_agent.unreal_executor import ram_ledger
        ram_ledger.ledger.register_blender(job_id)
    except Exception as exc:
        _log_failure_once('note_blender_claim', exc)


def forget_blender_claim(job_id) -> None:
    """The Blender job was released (FR-PC-RAM-5); a no-op for any other job id. Fallback: nothing."""
    try:
        module = sys.modules.get('sethlans_worker_agent.unreal_executor.ram_ledger')
        if module is not None:
            module.ledger.unregister_blender(job_id)
    except Exception as exc:
        _log_failure_once('forget_blender_claim', exc)


def blender_ram_block() -> str:
    """The Blender side of the RAM gate (FR-PC-RAM-6): ``''`` when a Blender job may start beside the running Unreal jobs.

    Otherwise why not: the free physical RAM or the commit headroom above its reserve is below what the
    running claims may still take, or a figure is not available (fail closed). Called only while an
    Unreal job holds a card. Fallback: blocked (the one-Unreal-job-per-machine behaviour), logged once.
    """
    try:
        from sethlans_worker_agent.unreal_executor import ram_ledger, reserve_local
        return reserve_local.blender_fits(ram_ledger.ledger)
    except Exception as exc:
        _log_failure_once('blender_ram_block', exc)
        return "the RAM check beside the running Unreal jobs failed."
