# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The cards Unreal may render on now, and why Unreal is off when there is none (FR-CL-1, FR-CU-5, FR-CU-6, O6).

``usable(section, inv)`` is pure: the Unreal cards in use (ticked, state
``ok`` or ``blender_lost``, a DXGI index or on Linux a PCI address; whatever the
compute method, C-23)
in PCI address order, and when there is none the FR-CU-6 reason, checked in
this order: no ticked card; ``SETHLANS_COMPUTE_CARDS`` names cards of more
than one brand (``env_brands``, FR-PC-BR-3); the OS probe failed (the
inventory came from Blender, FR-CI-6); ticked cards, none usable.

``evaluate(section, inv)`` is what claims are **offered**: those cards without
the ones of a make Unreal was not tested on here (``untested``, UL-CARD-3), the
ones whose memory use per process cannot be read (``unreal_memory``,
UL-CARD-8) and, on Linux, the ones ``vulkan_state`` leaves out (UL-CARD-1,
UL-CARD-3), with a reason when none is left. ``startable`` is the same without
the Vulkan part, for a start on the card a job already holds: that start makes
its own card map, and an older map must not take the card away from the job.
``usable`` is what is **measured**: a job already running on a card that
becomes unreadable keeps its samples of the whole card.

``current()`` evaluates the saved choice against the probe of the heartbeat's
card report (``web_ui.cards_cache.report_probe``): at most one OS probe per
heartbeat interval and none while an Unreal render holds the machine (the
cached probe is used then); ``current_usable()`` is the same for ``usable``.
Like the card GET it is display data only: no
alert, no stop, no rebuild, never Blender (S1). ``None`` when the saved
choice cannot be read (C-20) or no probe may run yet.

``current_keys(cached_only)`` gives the keys of those cards, ``()`` when
undecided; the poll path asks with ``cached_only`` (render per card
FR-PC-CAP-5: no probe on the poll path).

``disabled_reason()`` feeds ``runtime.status``; when ``current()`` cannot
decide, the last decided reason stands ('' until one was decided).
``_last_lock`` is a leaf lock.
"""
import threading
from typing import Callable, Dict, Optional, Tuple

from sethlans_worker_agent.cards import env_brands, matching, unreal_memory, vulkan_state
from sethlans_worker_agent.cards.identity import key_address

NO_TICK_REASON = "no graphics card is ticked for rendering (worker settings)"
NONE_USABLE_REASON = "no ticked graphics card can be used (see the card alerts)"
VULKAN_REASON = "Unreal cannot use a ticked graphics card: {why}"
PROBE_FAILED_REASON = "could not list the graphics cards through the operating system"

_last_lock = threading.Lock()
_last_reason = ''


def usable(section, inv) -> Tuple[tuple, str]:
    """``(Unreal cards in use, FR-CU-6 reason)``, readable per process or not: the cards to measure."""
    if not section.cards:
        return (), NO_TICK_REASON
    if env_brands.check(section, inv) is not None:
        return (), env_brands.MIXED_ENV_REASON
    if inv.os_probe_failed:
        return (), PROBE_FAILED_REASON
    cards = matching.evaluate(section, inv).unreal_cards
    return cards, '' if cards else NONE_USABLE_REASON


def untested(cards) -> Dict[str, str]:
    """``{key: reason}`` of the ``cards`` whose make Unreal was not tested on, on this system."""
    from sethlans_worker_agent import unreal_bridge
    reasons = {card.key: unreal_bridge.untested_make(card) for card in cards}
    return {key: reason for key, reason in reasons.items() if reason}


def startable(section, inv) -> Tuple[tuple, str]:
    """``(cards, reason)``: ``usable`` without the untested and unreadable ones; '' when there is a card."""
    found, reason = usable(section, inv)
    if not found:
        return (), reason
    refused = untested(found)
    cards = tuple(card for card in found if card.key not in refused)
    if not cards:
        return (), refused[found[0].key]
    readable = tuple(card for card in cards if not unreal_memory.cannot_be_read(card.key))
    return readable, '' if readable else unreal_memory.REASON


def evaluate(section, inv) -> Tuple[tuple, str]:
    """``(Unreal cards to offer, reason)``: ``startable`` without the ones Vulkan or their last start leave out."""
    cards, reason = startable(section, inv)
    left_out = {card.key: vulkan_state.why_not(card.key) for card in cards if card.by_vulkan}
    offered = tuple(card for card in cards if not left_out.get(card.key))
    if cards and not offered:
        reason = VULKAN_REASON.format(why=left_out[cards[0].key])
    return offered, reason


def current(cached_only: bool = False) -> Optional[Tuple[tuple, str]]:
    """``evaluate`` on the saved choice and the heartbeat's card probe; ``None`` when it cannot be decided.

    ``cached_only`` (the poll): the cached probe only, never a probe or a wait for one.
    """
    return _decide(evaluate, cached_only)


def current_usable(cached_only: bool = False) -> Optional[Tuple[tuple, str]]:
    """``current`` with ``usable``: the cards the GPU memory sampler measures (it asks with ``cached_only``)."""
    return _decide(usable, cached_only)


def _decide(rule: Callable, cached_only: bool) -> Optional[Tuple[tuple, str]]:
    from sethlans_worker_agent import config, unreal_bridge
    from sethlans_worker_agent.cards import store
    from sethlans_worker_agent.web_ui import cards_cache
    section = store.snapshot()
    if section.read_failed:
        return None
    if not section.cards:
        return rule(section, None)
    max_age = max(cards_cache.CACHE_SECONDS, float(config.HEARTBEAT_INTERVAL_SECONDS))
    probe = (cards_cache.cached_only_probe() if cached_only else
             cards_cache.report_probe(max_age, probe_allowed=unreal_bridge.drift_check_allowed()))
    return None if probe is None else rule(section, probe.inventory)


def current_keys(cached_only: bool = True) -> tuple:
    """The keys of the Unreal cards in use (``current``), in PCI address order; ``()`` when undecided."""
    found = current(cached_only=cached_only)
    return tuple(card.key for card in found[0]) if found is not None else ()


def disabled_reason() -> str:
    """The FR-CU-6 reason Unreal is disabled for now ('' when a card can be used); never raises."""
    global _last_reason
    try:
        found = current()
    except Exception:  # noqa: BLE001 - keep the last decision; the launch-time choice checks again
        found = None
    with _last_lock:
        if found is not None:
            _last_reason = found[1]
        return _last_reason


def address_of(card) -> Optional[str]:
    """``dddd:bb:dd.f`` of a card key, or ``None`` for a card without a PCI address."""
    address = key_address(card.key)
    if address is None:
        return None
    return f'{address[0]:04x}:{address[1]:02x}:{address[2]:02x}.{address[3]:x}'


def addresses(cards) -> frozenset:
    """The addresses of ``cards``; a card without an address is left out (O6)."""
    return frozenset(address for address in (address_of(card) for card in cards) if address is not None)


def reset_for_tests() -> None:
    """Forget the last decided reason, the unreadable cards and the card map. Test-only hook."""
    global _last_reason
    unreal_memory.reset_for_tests()
    vulkan_state.reset_for_tests()
    with _last_lock:
        _last_reason = ''
