# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What this worker stopped offering for Unreal until it restarts (#751).

``capabilities.snapshot`` puts it in the next heartbeat, so the manager does
not wait for work this worker will never take.  Whatever stops a card notes it
here (:func:`stop_card`); the refused projects are read from the record of the
card mismatches (:func:`refused_assets`).  Kept in memory only: a restart
starts with nothing.  ``_lock`` is a leaf.
"""
import threading
from typing import Set, Tuple

from sethlans_worker_agent.unreal_executor import adapter_log
from shared.unreal.worker_report import MAX_REFUSED_ASSETS

TOO_MANY_REASON = "This worker refuses too many Unreal projects; restart it to try them again"

_lock = threading.Lock()
_cards: Set[str] = set()


def stop_card(card_key: str) -> None:
    """No Unreal job runs on the card ``card_key`` (``pci:...``) until the worker restarts."""
    with _lock:
        _cards.add(card_key)


def refused_assets() -> Tuple[int, ...]:
    """The manager's ids of the assets whose jobs this worker refuses until it restarts, sorted."""
    return adapter_log.asset_ids()


def add_to(report: dict) -> dict:
    """``report`` with ``stopped_cards`` and ``refused_assets``; off when there are too many refused assets."""
    with _lock:
        cards = sorted(_cards)
    assets = list(refused_assets())
    if len(assets) > MAX_REFUSED_ASSETS:
        report.update(enabled=False, disabled_reason=report['disabled_reason'] or TOO_MANY_REASON)
        assets = assets[:MAX_REFUSED_ASSETS]
    report.update(stopped_cards=cards, refused_assets=assets)
    return report


def reset_for_tests() -> None:
    with _lock:
        _cards.clear()
