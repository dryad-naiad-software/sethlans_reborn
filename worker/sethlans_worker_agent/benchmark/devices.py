# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The live benchmark devices of this worker (BM-1, BM-2): ``cpu`` (when the profile has a CPU slot) and each card
of ``profile.cards``, cards in PCI address order first, as ``{"device_key", "identity", "settings_sig"}``.

The identity is the hardware, from the live inventory (``shared.benchmark_identity``: a card's kind
``vvvv:dddd:rrrr``, or ``apple:<name>`` for the Apple GPU) and, for ``cpu``, the CPU's name as the heartbeat
reports it. An empty identity means the hardware has none the manager would take.
"""
import functools
import re
from typing import Dict, List, Optional

from sethlans_worker_agent import config
from sethlans_worker_agent.benchmark import CPU_KEY, due
from sethlans_worker_agent.cards.identity import key_address
from shared.benchmark_identity import device_identity

_CPU_NAME_RE = re.compile(r'^[\w\s\-().@,/#+]*$', re.ASCII)  # the manager's cpu_name rule: it stores '' otherwise


def _card_kinds() -> Dict[str, Optional[str]]:
    """Card key -> identity from the live inventory (the cached probe of the heartbeat's card report).

    The name an Apple GPU is identified by is the one the card report sends (``cards.payload``).
    """
    from sethlans_worker_agent import unreal_bridge
    from sethlans_worker_agent.cards import payload
    from sethlans_worker_agent.web_ui import cards_cache
    probe = cards_cache.report_probe(max(cards_cache.CACHE_SECONDS, float(config.HEARTBEAT_INTERVAL_SECONDS)),
                                     probe_allowed=unreal_bridge.drift_check_allowed())
    cards = probe.inventory.cards if probe is not None else ()
    return {card.key: device_identity(card.key, card.vendor_id, card.device_id, card.revision_id,
                                      payload.text(card.name, payload.MAX_NAME) or card.key) for card in cards}


def _kind_of(kinds: Dict[str, Optional[str]], key: str) -> Optional[str]:
    if key in kinds:
        return kinds[key]
    address = key_address(key)  # the same card spelled another way
    return next((kind for other, kind in kinds.items() if address is not None and key_address(other) == address), None)


@functools.lru_cache(maxsize=1)  # the CPU's name never changes while the worker runs
def cpu_identity() -> str:
    from sethlans_worker_agent.cpu_detection import get_cpu_name
    name = get_cpu_name()
    return name if isinstance(name, str) and len(name) <= 255 and _CPU_NAME_RE.match(name) else ''


def live_devices(profile=None) -> List[dict]:
    """BM-1, BM-2: the devices to benchmark now. An empty ``identity`` means the hardware has no usable identity."""
    if profile is None:  # the e2e harness (BM-20) asks with the worker's own config
        from sethlans_worker_agent import job_processor
        profile = (job_processor.get_worker_capacity() or job_processor.init_capacity()).profile
    sig = due.settings_signature(profile)
    kinds = _card_kinds() if profile.cards else {}
    devices = [{'device_key': card.key, 'identity': _kind_of(kinds, card.key) or '', 'settings_sig': sig}
               for card in profile.cards]
    if profile.cpu_slot_count > 0:
        devices.append({'device_key': CPU_KEY, 'identity': cpu_identity(), 'settings_sig': sig})
    return devices


def reset_for_tests() -> None:
    cpu_identity.cache_clear()
