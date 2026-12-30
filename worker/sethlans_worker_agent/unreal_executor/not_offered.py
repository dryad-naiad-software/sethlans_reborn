# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What this worker stopped offering for Unreal; a restart clears it all (#751).

``capabilities.snapshot`` puts it in the next heartbeat, so the manager does
not wait for work this worker will never take.  Whatever stops a card notes it
here (:func:`stop_card`); the refused projects are read from ``refused_projects``
(:func:`refused_assets`).  Kept in memory only: a restart
starts with nothing.  ``_lock`` is a leaf.

The ticked cards of a make Unreal was not tested on here (``tested_makes``) are
stopped cards too; that never changes while the worker runs.

The cards that Vulkan or their last start leave out (``vulkan_state``, Linux) are
stopped cards too, read at each report: such a card is offered again as soon as
a new card map or a right start allows it.
"""
import logging
import threading
from typing import Optional, Set, Tuple

from sethlans_worker_agent.cards import in_use, unreal_cards, vulkan_state
from sethlans_worker_agent.unreal_executor import refused_projects, system_table, tested_makes
from shared.unreal.worker_report import MAX_REFUSED_ASSETS

logger = logging.getLogger(__name__)

TOO_MANY_REASON = "This worker refuses too many Unreal projects; restart it to try them again"

_lock = threading.Lock()
_cards: Set[str] = set()


def stop_card(card_key: str) -> None:
    """No Unreal job runs on the card ``card_key`` (``pci:...``) until the worker restarts."""
    with _lock:
        _cards.add(card_key)


def card_stopped_answering(card_key: str, fault: str) -> None:
    """The card is out for Unreal on this worker (claims, worker page) and in the next heartbeat (#756 UL-HANG-2)."""
    vulkan_state.stopped_answering(card_key, fault)
    stop_card(card_key)


def card_fault(card_key: str, fault: str, project: str, asset_id: Optional[int], project_id: str = '') -> None:
    """A start of ``project`` ended by itself because the driver took the card from it (#783): after several in a row
    the card is stopped, or the project is refused (``vulkan_state.count_fault`` tells which of the two is bad)."""
    bad = vulkan_state.count_fault(card_key, project_id, project)
    if bad == vulkan_state.BAD_CARD:
        card_stopped_answering(card_key, fault)
        return
    logger.warning("Graphics card %s stopped answering during an Unreal start (driver report: %s). It stays in use.",
                   card_key, fault)
    if bad:
        refuse_for_card(refused_projects.CARD_FAULT, project, asset_id)


def refuse_for_card(reason: str, project: str, asset_id: Optional[int]) -> None:
    """No more jobs of the project on this worker until it restarts (``CARD_FAULT`` or ``CARD_HANG``)."""
    refused_projects.refuse(reason, project, asset_id)
    logger.error("Unreal jobs of project %s are refused on this worker: %s", project,
                 refused_projects.REASONS[reason])


def refused_assets() -> Tuple[int, ...]:
    """The manager's ids of the assets whose jobs this worker refuses, sorted (how long: ``refused_projects``)."""
    return refused_projects.asset_ids()


def _left_out_cards() -> Set[str]:
    """The ticked cards Vulkan or their last start leave out; none before the first card map.

    From the cached card probe: the report must not wait for another one."""
    record = system_table.find()
    if record is None or not record.vulkan_cards:
        return set()
    found = unreal_cards.current_usable(cached_only=True)
    cards = found[0] if found is not None else ()
    return {card.key for card in cards if card.by_vulkan and vulkan_state.left_out(card.key)}


def add_to(report: dict) -> dict:
    """``report`` with ``stopped_cards`` and ``refused_assets``; off when there are too many refused assets."""
    untested = tested_makes.refused_cards()
    for key, reason in untested.items():
        in_use.log_once(logger, logging.WARNING, "Graphics card %s: %s", key, reason)
    left_out = _left_out_cards() | set(untested)
    with _lock:
        cards = sorted(_cards | left_out)
    assets = list(refused_assets())
    if len(assets) > MAX_REFUSED_ASSETS:
        report.update(enabled=False, disabled_reason=report['disabled_reason'] or TOO_MANY_REASON)
        assets = assets[:MAX_REFUSED_ASSETS]
    report.update(stopped_cards=cards, refused_assets=assets)
    return report


def reset_for_tests() -> None:
    with _lock:
        _cards.clear()
