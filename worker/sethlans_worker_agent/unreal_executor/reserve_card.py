# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The card an Unreal claim holds (FR-PC-CAP-3, FR-PC-SEL-1).

``choose(params, gate, card_keys, deps)`` runs in ``Reserver.try_reserve`` on
the agent-loop thread, after the fresh gate. It returns ``(key, '')`` or
``(None, reason)``; with a reason the reserver declines the job, so the claim
walk moves on to the next job instead of stopping on a card it cannot hold.

- ``free_now(card_keys, deps)``: the free Unreal cards in use, which the
  static and the fresh gate each read at their step; the gate takes the
  first of them, in card order, on which the job fits (FR-PC-SEL-1).
- A gated job holds the Unreal card in use at the gated card's address (the
  inventory's key, so every hold of one card has one spelling); it is
  declined if that card was taken since the fresh gate read the free cards.
- A ``shots`` job (no memory gate) holds the first free Unreal card in use.
- The reading override (``SETHLANS_UNREAL_VRAM_MB``, no card key) allows
  one Unreal job at a time: declined while any Unreal job holds a card;
  otherwise it holds the first card by card order of the Unreal cards in use
  (``ReserveDeps.card_order_key``, ``adapter_choice.card_order_key``), the card its first
  launch is then asked for, so the held card is the card it renders on.

``override_blocks(capacity)`` is the poll's side of the reading override (FR-PC-SEL-5,
through ``unreal_bridge.can_take_unreal``): no Unreal job is asked for while
one holds a card. The INFO line is logged once per process.

``free_keys`` and ``has_unreal_job`` come from ``ReserveDeps.capacity`` (the
worker's ``WorkerCapacity``). The hold in ``job_claim`` stays the final check.
"""
import logging
import threading
from typing import Optional, Tuple

from sethlans_worker_agent.cards.identity import key_address

logger = logging.getLogger(__name__)

NO_FREE_CARD = "no Unreal card in use is free."
OVERRIDE_ONE_JOB = "the GPU memory override allows one Unreal job at a time on this worker."
NO_ORDERED_CARD = "no Unreal card to render on could be chosen."

_logged_lock = threading.Lock()  # leaf lock
_override_logged = False


def _log_override_once() -> None:
    global _override_logged
    with _logged_lock:
        if _override_logged:
            return
        _override_logged = True
    logger.info("The GPU memory override is set: this worker runs one Unreal job at a time.")


def free_now(card_keys: tuple, deps) -> Optional[Tuple[str, ...]]:
    """The free keys among the Unreal cards in use; ``None`` (every card free) without card keys or capacity."""
    if not card_keys:
        return None
    capacity = deps.capacity() if deps.capacity is not None else None
    return tuple(card_keys) if capacity is None else capacity.free_keys(card_keys)


def override_blocks(capacity) -> bool:
    """FR-PC-SEL-5: the reading override is set and an Unreal job holds a card, so none is asked for."""
    from sethlans_worker_agent import config_unreal
    if config_unreal.VRAM_MB <= 0:
        return False
    _log_override_once()
    return capacity.has_unreal_job()


def _inventory_key(gated: str, card_keys: tuple) -> str:
    address = key_address(gated)
    return next((key for key in card_keys if address is not None and key_address(key) == address), gated)


def choose(params, gate, card_keys: tuple, deps) -> Tuple[Optional[str], str]:
    """``(key to hold, '')`` or ``(None, why the job is declined)``."""
    capacity = deps.capacity() if deps.capacity is not None else None
    if capacity is None and not card_keys:
        return gate.card_key, ''  # nothing to check against (test deps without cards or capacity)
    if params.is_shots:
        free = capacity.free_keys(card_keys) if capacity is not None else tuple(card_keys)
        return (free[0], '') if free else (None, NO_FREE_CARD)
    if gate.card_key is None:
        if capacity is not None and capacity.has_unreal_job():
            return None, OVERRIDE_ONE_JOB
        _log_override_once()
        key = deps.card_order_key() if deps.card_order_key is not None else (card_keys[0] if card_keys else None)
        if key is None:
            return None, NO_ORDERED_CARD
    else:
        key = _inventory_key(gate.card_key, card_keys)
    if capacity is not None and not capacity.free_keys((key,)):
        return None, f"its graphics card {key} is held by another job."
    return key, ''


def reset_for_tests() -> None:
    global _override_logged
    with _logged_lock:
        _override_logged = False
