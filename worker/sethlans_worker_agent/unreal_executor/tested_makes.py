# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which graphics cards Unreal work is taken on, by their make (UL-CARD-3).

A system's record names the makes that real renders were right on. A card of
another make, or of an unknown one, takes no Unreal work there; Blender still
renders on it. The code for the other makes stays, and the variable opens them
for a test: only ``_limited`` reads both.
"""
import os
from typing import Dict, Optional

from sethlans_worker_agent.cards import brand, unreal_cards
from sethlans_worker_agent.unreal_executor import system_table
from sethlans_worker_agent.unreal_executor.system_record import SystemRecord

NOT_TESTED = "Unreal on {system} has not been tested on {make} yet, so this card takes no Unreal work."


def _limited() -> Optional[SystemRecord]:
    """This system's record when it takes some makes only."""
    record = system_table.find()
    if record is None or record.tested_makes is None or os.environ.get(record.open_makes_variable) == '1':
        return None
    return record


def refusal(card) -> str:
    """Why the inventory ``card`` takes no Unreal work on this system, or ``''``."""
    record = _limited()
    if record is None:      # every make is taken, so none has to be known
        return ''
    make = brand.brand(card)
    if make in record.tested_makes:
        return ''
    known = make in brand.VENDOR_BRANDS.values() or make in brand.BACKEND_BRANDS.values()
    return NOT_TESTED.format(system=record.label, make=f'{make} cards' if known else "cards of this make")


def refused_cards() -> Dict[str, str]:
    """``{key: reason}`` of the ticked cards that ``refusal`` refuses, from the cached card probe: the reports to the
    manager must not wait for another one. Asks nothing where every make is taken."""
    found = unreal_cards.current_usable(cached_only=True) if _limited() is not None else None
    return unreal_cards.untested(found[0]) if found is not None else {}
