# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The number of a card for one Unreal start on Vulkan, and what follows when it or the proof is missing.

* ``numbered`` (UL-CARD-2): the chosen card with the number for this start.
  Settings an earlier project left for the graphics drivers are removed first,
  because the map child loads the same drivers as Unreal;
* ``entry_for_start`` (UL-CARD-2, UL-CARD-3): a new card map in the
  environment of this start, and the one entry with the card's PCI address. The
  start uses its ``index`` for ``-graphicsadapter`` and keeps the entry and the
  count for the proof (``vulkan_log.VulkanWatch``). Without exactly one entry
  nothing is started: the card is not offered until a new map is right
  (``vulkan_state``), an alert names it, and the ``LocalConflict`` hands the
  job back. The map is noted before anything is raised, so the next claim
  already sees that the card is out.
* ``without_proof`` (UL-CARD-6): the job goes back when a start's memory never
  showed that it ran on the card. One such start can be chance; the second in a
  row takes the card out, with an alert (#824). It says nothing about the
  project, so no project is refused; a start seen on another card is ``adapter_log.report``'s.
* ``driver_text``, for the memory reports: the driver's own version text in
  the form the manager takes.
"""
import logging
import re
import time
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Tuple

from sethlans_worker_agent.cards import vulkan_map, vulkan_state
from sethlans_worker_agent.unreal_executor import launch_env, profile_leftovers, system_table
from sethlans_worker_agent.unreal_executor.outcomes import LocalConflict

logger = logging.getLogger(__name__)

ALERT_KIND = 'adapter_mismatch'  # adapter_log.MISMATCH
NO_PROOF = "Too little of Unreal's graphics memory was seen on this card to show that the start ran there"
MAX_DRIVER_CHARS = 40
_NOT_IN_A_DRIVER = re.compile(r'[^0-9A-Za-z.\-]+', re.ASCII)


def _alert(key: str, name: str, detail: str, add_alert: Optional[Callable]) -> None:
    from sethlans_worker_agent.cards import store
    try:
        (add_alert or store.add_alert)(ALERT_KIND, key, name, detail)
    except Exception:  # noqa: BLE001 - the job is still handed back
        logger.exception("The %s alert for %s could not be saved.", ALERT_KIND, key)


def entry_for_start(key: str, name: str, env: Mapping[str, str], cwd: str, *,
                    make: Callable = vulkan_map.make, add_alert: Optional[Callable] = None,
                    check_stop: Optional[Callable[[], None]] = None, clock: Callable[[], float] = time.monotonic,
                    ) -> Tuple[vulkan_map.VulkanDevice, int]:
    """``(entry, how many devices Vulkan lists)`` of the card ``key`` for the start that gets ``env``."""
    if vulkan_state.stuck():
        raise LocalConflict('local_conflict', vulkan_state.STUCK)
    found = make(env, cwd)
    vulkan_state.note(found, clock())
    entry, reason = vulkan_map.find(found, key, name)
    if entry is None:
        if check_stop is not None:
            check_stop()    # raises when a stop is known: the child may have ended with it, so no alert
        logger.critical("Nothing is started on graphics card %s (%s): %s.", key, ascii(name), ascii(reason))
        _alert(key, name, f"Unreal was not started: {reason}", add_alert)
        raise LocalConflict('local_conflict', f"{reason}; the job goes back to the queue.")
    logger.info("Vulkan lists %s (%s) as device %d of %d.", key, ascii(entry.name), entry.index, len(found.devices))
    return entry, len(found.devices)


def trash_of(cache_dir) -> Path:
    return Path(cache_dir) / 'trash'


def environment(profile, cache_dir) -> Dict[str, str]:
    """The environment of a start in ``profile``, once nothing in it can steer the drivers. ``RuntimeError`` if not.

    A warm-up start has one variable more, the path of its params, which no driver reads.
    """
    left = profile_leftovers.remove(profile, trash_of(cache_dir))
    if left:
        raise RuntimeError(left)
    return launch_env.build(profile)


def numbered(choice, ctx, runner=None, make: Callable = vulkan_map.make):
    """``choice`` (``adapter_choice.Choice``) with the number, the entry and the count for the start that ``ctx``
    (``command.LaunchContext``) is for; unchanged where cards have DXGI numbers.
    ``runner`` (``phases.PhaseRunner``) knows of a stop."""
    if not system_table.current().vulkan_cards:
        return choice
    try:
        env = environment(ctx.profile, ctx.cache_dir)
    except RuntimeError as exc:
        raise LocalConflict('local_conflict', f"the farm profile could not be cleaned: {exc}") from exc
    entry, count = entry_for_start(choice.key, choice.name, env, str(ctx.cache_dir), make=make,
                                   check_stop=runner.check_stop if runner is not None else None)
    return choice._replace(index=entry.index, entry=entry, count=count)


def without_proof(key: str, name: str, add_alert: Optional[Callable] = None) -> LocalConflict:
    """The ``LocalConflict`` that hands the job back; the second in a row also takes the card out, with an alert."""
    if vulkan_state.unproven(key):
        _alert(key, name, NO_PROOF, add_alert)
    return LocalConflict('local_conflict', f"{NO_PROOF}; the job goes back to the queue.")


def driver_text(driver_info: str) -> Optional[str]:
    """``Mesa 26.2.4-arch1`` as ``Mesa-26.2.4-arch1``: what the API takes, 40 characters; ``None`` when unknown."""
    text = _NOT_IN_A_DRIVER.sub('-', driver_info)[:MAX_DRIVER_CHARS]
    return text if re.search(r'[0-9A-Za-z]', text, re.ASCII) else None
