# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which cards Vulkan and the last renders allow for Unreal (UL-CARD-1, UL-CARD-3, UL-CARD-6).

A card is offered when the newest card map (``vulkan_map``) lists its PCI
address exactly once and its last two starts did not both end without the memory proof.
``why_not(key)`` is '' then, else the reason for the worker page. Before the
first map no card is offered.

Graphics built into a processor are left out by Vulkan's device type, whatever
their make: they share the computer's memory, and no render was tried on them.

Every map is noted here, also the one made for a start, so a card whose start
found no right entry is not offered until a new map is right. That map comes
from ``refresh_due``: a minute after the last one while a ticked card is
missing from it. A map child that could not be ended may hang the next one too,
and the list has no single card to blame, so no map is made and no card is
offered again until the worker restarts.

A start without a proof (``unproven``) only counts at first: a very short one can
be over before its memory was read (#824). The second in a row takes the card
out. A right proof on it (``proven``) or a restart of the worker ends the count
and brings the card back. The same job cannot go round for ever: each of these
returns counts as one of its tries at the manager.

A card that stopped answering during an Unreal start (``stopped_answering``,
#756) is out until the worker restarts, whatever Vulkan lists. A start that ended
by itself on a fault of the card only counts (``count_fault``, #783). The third
one with no good job on that card in between (``recovered``) tells which of the two
is bad: the card, when the faults came from more than one project or this version of
the project ended well on another card of this computer, else the project, whose
faults then leave every card. A project is its id, so a new upload is no second
one; a version is its files (``refused_projects.project_key``).

This is about new work. A start always uses the map made for it, never the one
kept here. ``_lock`` is a leaf lock.
"""
import logging
import threading
from typing import Dict, Iterable, List, Optional, Set

from sethlans_worker_agent.cards import vulkan_map

logger = logging.getLogger(__name__)

REFRESH_SECONDS = 60.0
NO_MAP = "the worker has not yet asked Vulkan for its graphics cards"
STUCK = "a graphics driver does not answer; restart the worker, and this computer if that does not help"
BUILT_IN = "it is built into the processor, and Unreal work goes to graphics cards of their own only"
UNPROVEN = ("the last two Unreal starts on this graphics card could not be shown to run on it; restart the worker to "
            "try it again")
STOPPED = "it stopped answering (driver report: {fault}); restart the worker, and this computer if that does not help"

UNPROVEN_IN_A_ROW = 2
FAULTS_IN_A_ROW = 3  # one or two can be chance, on a card and with a project that are both sound
BAD_CARD, BAD_PROJECT = 'card', 'project'

_lock = threading.Lock()
_map: Optional[vulkan_map.VulkanMap] = None
_made_at = 0.0
_stuck = False
_unproven: Dict[str, int] = {}   # card key -> its starts without a proof since the last one with it
_dead: Dict[str, str] = {}       # card key -> reason, for the cards that stopped answering
_faults: Dict[str, List[str]] = {}   # card key -> ids of the projects whose starts ended on its faults since a good job
_rendered: Dict[str, Set[str]] = {}  # version -> the cards a job of it ended well on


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
        newest, is_stuck, dead_reason = _map, _stuck, _dead.get(key, '')
        is_unproven = _unproven.get(key, 0) >= UNPROVEN_IN_A_ROW
    if is_stuck or dead_reason:
        return dead_reason or STUCK
    if newest is None:
        return NO_MAP
    found, reason = vulkan_map.find(newest, key)
    if found is not None and found.type == vulkan_map.BUILT_IN:
        return BUILT_IN
    return reason or (UNPROVEN if is_unproven else '')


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


def refresh_due(keys: Iterable[str], now: float) -> bool:
    """A new map is wanted: none yet, or one of the ticked cards ``keys`` is not right in the last one."""
    with _lock:
        newest, made_at, is_stuck = _map, _made_at, _stuck
    if is_stuck:
        return False
    if newest is None:
        return True
    return now - made_at >= REFRESH_SECONDS and any(vulkan_map.find(newest, key)[0] is None for key in keys)


def unproven(key: str) -> bool:
    """A start on ``key`` ended without the proof that it ran there; true when that was one too many in a row and
    the card takes no new work. Call it before the release."""
    with _lock:
        _unproven[key] = _unproven.get(key, 0) + 1
        out = _unproven[key] >= UNPROVEN_IN_A_ROW
    if out:
        logger.error("Unreal takes no work on graphics card %s: %s.", key, UNPROVEN)
    else:
        logger.warning("An Unreal start on graphics card %s could not be shown to run on it; one more in a row, and "
                       "the card takes no Unreal work.", key)
    return out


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


def count_fault(key: str, project_id: str, version: str) -> str:
    """One more start of the project on ``key`` ended on a fault of the card: ``BAD_CARD``, ``BAD_PROJECT`` (its faults
    then count on no card), or ``''`` while there are too few in a row. Without a ``project_id`` the ``version``
    stands for the project."""
    project = project_id or version
    with _lock:
        faults = _faults.setdefault(key, [])
        faults.append(project)
        if len(faults) < FAULTS_IN_A_ROW:
            return ''
        if set(faults) != {project} or _rendered.get(version, set()) - {key}:
            return BAD_CARD
        for others in _faults.values():  # it was the project: its faults say nothing about any card
            others[:] = [other for other in others if other != project]
        return BAD_PROJECT


def recovered(key: str, version: str) -> None:
    """A job of the project's ``version`` on ``key`` ended well."""
    with _lock:
        _faults.pop(key, None)
        _rendered.setdefault(version, set()).add(key)


def reset_for_tests() -> None:
    global _map, _made_at, _stuck
    with _lock:
        _map, _made_at, _stuck = None, 0.0, False
        _unproven.clear()
        _dead.clear()
        _faults.clear()
        _rendered.clear()
