# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which cards Vulkan and the last renders allow for Unreal (UL-CARD-1, UL-CARD-3, UL-CARD-6).

A card is offered when the newest card map (``vulkan_map``) lists its PCI
address exactly once and its last start did not end without the memory proof.
``why_not(key)`` is '' then, else the reason for the worker page. Before the
first map no card is offered.

Every map is noted here, also the one made for a start, so a card whose start
found no right entry is not offered until a new map is right. That map comes
from ``refresh_due``: a minute after the last one while a ticked card is
missing from it. A map child that could not be ended may hang the next one too,
and the list has no single card to blame, so no map is made and no card is
offered again until the worker restarts.

A card without a proof (``unproven``) comes back with the next right proof on
it (``proven``) or a restart of the worker.

A card that stopped answering during an Unreal start (``stopped_answering``,
#756) is out until the worker restarts, whatever Vulkan lists.

This is about new work. A start always uses the map made for it, never the one
kept here. ``_lock`` is a leaf lock.
"""
import logging
import threading
from typing import Dict, Iterable, Optional, Tuple

from sethlans_worker_agent.cards import vulkan_map

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 60.0
NO_MAP = "the worker has not yet asked Vulkan for its graphics cards"
STUCK = "a graphics driver does not answer; restart the worker, and this computer if that does not help"
UNPROVEN = ("the last Unreal start on this graphics card could not be shown to run on it; restart the worker to try "
            "it again")
STOPPED = "it stopped answering (driver report: {fault}); restart the worker, and this computer if that does not help"

_lock = threading.Lock()
_map: Optional[vulkan_map.VulkanMap] = None
_made_at = 0.0
_stuck = False
_unproven: Dict[str, str] = {}   # card key -> reason
_dead: Dict[str, str] = {}       # the same, for the cards that stopped answering


def note(found: vulkan_map.VulkanMap, now: float) -> None:
    """Keep the newest map; ``now`` is ``time.monotonic()``."""
    global _map, _made_at, _stuck
    with _lock:
        _map, _made_at, _stuck = found, now, _stuck or found.stuck


def stuck() -> bool:
    """A map child could not be ended: ask Vulkan nothing more."""
    with _lock:
        return _stuck


def why_not(key: str) -> str:
    """'' when Unreal may take new work on the card ``key``, else why not."""
    with _lock:
        newest, is_stuck, unproven_reason, dead_reason = _map, _stuck, _unproven.get(key, ''), _dead.get(key, '')
    if is_stuck or dead_reason:
        return dead_reason or STUCK
    if newest is None:
        return NO_MAP
    return vulkan_map.find(newest, key)[1] or unproven_reason


def entry(key: str) -> Optional[vulkan_map.VulkanDevice]:
    """The card's entry in the newest map, ``None`` when it has none that is right or there is no map yet."""
    with _lock:
        newest = _map
    return vulkan_map.find(newest, key)[0] if newest is not None else None


def left_out(key: str) -> str:
    """``why_not`` for the worker page and the heartbeat: '' before the first map, so also on a worker that never
    renders Unreal and asks Vulkan nothing."""
    reason = why_not(key)
    return '' if reason == NO_MAP else reason


def stopped(keys: Iterable[str]) -> Tuple[str, ...]:
    """The cards of ``keys`` that take no new Unreal work now, sorted."""
    return tuple(sorted(key for key in keys if why_not(key)))


def refresh_due(keys: Iterable[str], now: float) -> bool:
    """A new map is wanted: none yet, or one of the ticked cards ``keys`` is not right in the last one."""
    with _lock:
        newest, made_at, is_stuck = _map, _made_at, _stuck
    if is_stuck:
        return False
    if newest is None:
        return True
    return now - made_at >= REFRESH_SECONDS and any(vulkan_map.find(newest, key)[0] is None for key in keys)


def unproven(key: str) -> None:
    """A start on ``key`` ended without the proof that it ran there: no new work on it. Call it before the release."""
    with _lock:
        _unproven[key] = UNPROVEN
    logger.error("Unreal takes no work on graphics card %s: %s.", key, UNPROVEN)


def proven(key: str) -> None:
    """A start on ``key`` was shown to run there."""
    with _lock:
        _unproven.pop(key, None)


def stopped_answering(key: str, fault: str) -> None:
    """The driver reported ``fault`` and a start on ``key`` never went on: no new work on it. Call it before the end
    of the job."""
    with _lock:
        _dead[key] = STOPPED.format(fault=fault)
    logger.critical("Unreal takes no work on graphics card %s: %s.", key, STOPPED.format(fault=fault))


def reset_for_tests() -> None:
    global _map, _made_at, _stuck
    with _lock:
        _map, _made_at, _stuck = None, 0.0, False
        _unproven.clear()
        _dead.clear()
