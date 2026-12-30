# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
How busy the AMD cards of a Linux computer are, from the driver itself (#839).

``gpu_busy_percent`` in a card's device directory is the load the ``amdgpu``
driver reports, a whole number from 0 to 100. It is the file ``rocm-smi
--showuse`` reads, also once per call, so no tool is needed. A built-in chip
counts like any other AMD card, as it did with that tool.

A sleeping card does nothing and is left alone: on older kernels reading its
load wakes it, so ``power/runtime_status`` is read first. A card whose load
cannot be read is unknown.

A computer with an NVIDIA card is judged by ``nvidia-smi`` alone: the AMD chip
built into its processor must not decide when that tool gives no answer once.
"""
import logging
import re
from typing import Optional

from sethlans_worker_agent.cards import os_probe_linux
from sethlans_worker_agent.gpu_memory import linux_backend

logger = logging.getLogger(__name__)

_PERCENT = re.compile(r'[0-9]{1,3}')
_ASLEEP = ('suspended', 'suspending')


def _load(directory: str) -> Optional[int]:
    """The load of one card in percent: 0 while it sleeps, ``None`` when it cannot be read."""
    if os_probe_linux.read_text(f'{directory}/power/runtime_status') in _ASLEEP:
        return 0
    text = os_probe_linux.read_text(f'{directory}/gpu_busy_percent')
    if not text or not _PERCENT.fullmatch(text) or int(text) > 100:
        return None
    return int(text)


def any_above(threshold_pct: int, sys_root: str = '/sys') -> Optional[bool]:
    """Whether an AMD card's load is above the threshold; ``None`` when no card's load is known."""
    cards = os_probe_linux.probe(sys_root=sys_root) or ()
    if any(card.vendor_id == linux_backend.NVIDIA_VENDOR for card in cards):
        return None
    known = False
    for card in cards:
        if card.vendor_id != linux_backend.AMD_VENDOR:
            continue
        directory = linux_backend.device_dir(card.key, sys_root)
        load = _load(directory) if directory else None
        if load is None:
            continue
        if load > threshold_pct:
            logger.debug("The AMD card %s is at %d %%.", card.key, load)
            return True
        known = True
    return False if known else None
