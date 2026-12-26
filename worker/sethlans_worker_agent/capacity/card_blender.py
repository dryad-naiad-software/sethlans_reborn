# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The Blender device list the card checks and the card pages join with the OS list (FR-CK-1, FR-CK-2).

``known()`` is the list of the last trusted fresh detection, else the startup
cache: the periodic check (when it does not detect), the start check, the
rebuild and the card display (page, manager report, warnings) all use it, so
they agree, also after a start whose detections all failed (#723).

``from_detection(fresh, os_cards, profile)`` turns a fresh detection into the
list a check uses. A detection that ran with another installed Blender
because the remembered one is gone or keeps failing (``drift.fallback_detection_executable``)
and that does not offer a card of the profile is not trusted: another
version can name or group devices differently, so this is not read as
``blender_lost``. The known list is kept and one WARNING per card says so.

Threads: only the agent-loop thread writes, in ``from_detection``; any thread
may read with ``known()`` or ``last_fresh()``. The list and its version are one
tuple, replaced as a whole and never changed in place, so a reader never sees a
new list with an old version. An unchanged result keeps the same tuple.
"""
import logging

from sethlans_worker_agent.capacity.drift import fallback_detection_executable
from sethlans_worker_agent.cards import inventory, startup_log
from sethlans_worker_agent.cards.os_probe import log_once
from sethlans_worker_agent.tool_manager import installed_version_of

logger = logging.getLogger(__name__)

_last_fresh = None  # (Blender records, version) of the last trusted fresh detection


def known():
    """``(blender_cards, version)``: the last trusted fresh detection, else the startup cache (any thread).

    The cache is read first: a Blender is adopted into it only after the fresh
    list was stored, so its executable is never shown beside a failed start's empty list.
    """
    cached = startup_log.cached_blender_list()
    fresh = _last_fresh
    return ([dict(record) for record in fresh[0]], fresh[1]) if fresh is not None else cached


def last_fresh():
    """The stored tuple itself, or None: a changed list is another object (``web_ui.cards_cache``)."""
    return _last_fresh


def _records(fresh, cached):
    """Blender records of the fresh pairs; a device of the startup list keeps its name."""
    names = {record.get('id'): record.get('name') for record in cached} if isinstance(cached, list) else {}
    return [{'id': device_id, 'type': backend, **({'name': names[device_id]} if names.get(device_id) else {})}
            for device_id, backend in fresh]


def from_detection(fresh, os_cards, profile):
    """``(blender_cards, version, trusted)`` for the pairs a fresh detection returned."""
    global _last_fresh
    cached, version = startup_log.cached_blender_list()
    records = _records(fresh, cached)
    fallback = fallback_detection_executable()
    version = installed_version_of(fallback) if fallback else version
    if fallback:
        offered = {card.key for card in inventory.build(os_cards, records, version).cards if card.blender is not None}
        missing = [card for card in profile.cards if card.key not in offered]
        if missing:
            for card in missing:
                log_once(logger, logging.WARNING, "Blender %s does not offer %s (%s); the device list in use is kept.",
                         version or '(version unknown)', ascii(card.name), card.key)
            return (*known(), False)
    stored = (tuple(dict(record) for record in records), version)
    if stored != _last_fresh:
        _last_fresh = stored
    return records, version, True


def reset_for_tests() -> None:
    """Forget the last fresh list. Test-only hook."""
    global _last_fresh
    _last_fresh = None
