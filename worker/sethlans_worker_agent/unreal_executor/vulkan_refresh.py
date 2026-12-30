# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The card map that tells which cards may be offered for Unreal (UL-CARD-1, UL-CARD-3).

One thread of its own makes it when the worker starts, and again while a ticked
card is missing from the last one (``vulkan_state.refresh_due``): a map child
may take ``vulkan_map.LIMIT_SECONDS``, and neither the heartbeat nor the poll
may wait for that. Until the first map no card is offered; ``wait_for_first``
gives it a moment, so that the worker's first report is right.

The child runs in the environment of a start in the first slot's farm profile.
It does nothing on a system whose cards have DXGI numbers.
"""
import logging
import threading
import time
from typing import Optional

from sethlans_worker_agent.cards import unreal_cards, vulkan_map, vulkan_state
from sethlans_worker_agent.unreal_executor import system_table, tested_makes, user_state, vulkan_launch

logger = logging.getLogger(__name__)

CHECK_SECONDS = 10.0
FIRST_MAP_S = vulkan_map.LIMIT_SECONDS + 2.0
STOP_S = vulkan_map.LIMIT_SECONDS + vulkan_map.KILL_WAIT_SECONDS

_lock = threading.Lock()  # leaf lock
_running: Optional['_Refresher'] = None


def _ticked_keys() -> tuple:
    found = unreal_cards.current_usable(cached_only=True)
    refused = tested_makes.refused_cards()                  # no map helps those
    return tuple(card.key for card in found[0] if card.key not in refused) if found is not None else ()


def _new_map(cache_dir: str) -> vulkan_map.VulkanMap:
    profile = user_state.profile_dir(cache_dir)
    try:
        if user_state.missing_folders(profile):  # before the first job; else a running job's start sees to them
            user_state.repair_profile(profile, vulkan_launch.trash_of(cache_dir))
        env = vulkan_launch.environment(profile, cache_dir)
    except Exception as exc:  # noqa: BLE001 - no map, so no card is offered; asked for again in a minute
        logger.warning("The Vulkan check was not started: %s", exc)
        return vulkan_map.VulkanMap(problem=vulkan_map.FAILED)
    return vulkan_map.make(env, cache_dir)


def refresh(cache_dir: str) -> None:
    """Make and keep a new map, if one is due."""
    if vulkan_state.refresh_due(_ticked_keys(), time.monotonic()):
        vulkan_state.note(_new_map(cache_dir), time.monotonic())


class _Refresher:

    def __init__(self, cache_dir: str):
        self.cache_dir = cache_dir
        self.first, self._stop = threading.Event(), threading.Event()
        self.thread = threading.Thread(target=self._run, name='unreal-vulkan-map', daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                refresh(self.cache_dir)
            except Exception:  # noqa: BLE001 - the thread must live: without it a card never comes back
                logger.exception("The list of Vulkan's graphics cards could not be renewed.")
            self.first.set()
            self._stop.wait(CHECK_SECONDS)

    def stop(self, timeout: float) -> bool:
        self._stop.set()
        self.thread.join(timeout)
        return not self.thread.is_alive()


def start(cache_dir) -> None:
    """Start the thread, once, on a system whose cards Unreal takes from Vulkan's list."""
    global _running
    if not system_table.current().vulkan_cards:
        return
    with _lock:
        if _running is not None:
            return
        _running = refresher = _Refresher(str(cache_dir))
    refresher.thread.start()


def wait_for_first(timeout: float = FIRST_MAP_S) -> None:
    """Until the first map is there, at most ``timeout`` seconds; at once without the thread."""
    with _lock:
        refresher = _running
    if refresher is not None:
        refresher.first.wait(timeout)


def reset_for_tests() -> None:
    """Stop the thread. Test-only hook."""
    global _running
    with _lock:
        refresher, _running = _running, None
    if refresher is not None and not refresher.stop(STOP_S):
        raise RuntimeError("the Vulkan map thread did not stop")
