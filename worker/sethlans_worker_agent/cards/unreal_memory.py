# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Cards whose memory use per process cannot be read are not offered for Unreal (UL-CARD-8).

Without that figure a render cannot be shown to run on its card. ``note``
gets every whole reading of the GPU memory sampler, before it is cut to the
Unreal cards in use, so a card that is not offered is still looked at and
comes back by itself. Only a reading that asked per process says anything
(``reading.asked``); Windows readings never do, so nothing changes there.

This is about new work only: claims, launches and what the heartbeat tells
the manager. The sampler goes on measuring the card (``unreal_cards.usable``),
so a job already running on it keeps its samples, its verdict and its
warnings.

A card is unreadable from the first sample without its figure. Once it has
been read, that takes ``UNREAD_SAMPLES`` such samples in a row and
``UNREAD_AFTER_S`` since its last figure: a render samples about once a
second, and one failed stretch of a few seconds must not take a card away.
The next figure clears it. A card no sample has asked for is not unreadable.
Where ``nvidia-smi`` cannot be ended and so is not started again, no figure can
come any more: every card a sample has asked for is unreadable at once, until
the worker has been restarted (UL-PROC-3).

``_lock`` is a leaf lock.
"""
import logging
import threading
from typing import Dict, NamedTuple, Optional

from sethlans_worker_agent.gpu_memory import nvidia_smi

logger = logging.getLogger(__name__)

UNREAD_SAMPLES = 3
UNREAD_AFTER_S = 60.0
REASON = "the worker cannot read how much graphics memory a single program uses on any ticked graphics card"
CARD_TEXT = "Unreal does not render on {card}: the worker cannot read how much of its memory a single program uses."


class _State(NamedTuple):
    read_at: Optional[float] = None   # taken_at of the last sample with the figure
    unread: int = 0                   # samples in a row without it
    unread_for_s: float = 0.0         # from read_at to the last of them

    def after(self, read: bool, taken_at: float) -> '_State':
        if read:
            return _State(taken_at)
        return _State(self.read_at, self.unread + 1, 0.0 if self.read_at is None else taken_at - self.read_at)

    @property
    def unreadable(self) -> bool:
        if self.read_at is None:
            return self.unread > 0
        return self.unread >= UNREAD_SAMPLES and self.unread_for_s >= UNREAD_AFTER_S


_lock = threading.Lock()
_states: Dict[str, _State] = {}


def note(reading) -> None:
    """Keep what one whole reading says about each card; a change is logged."""
    if reading is None or reading.asked is None:
        return
    read = reading.per_pid or {}
    with _lock:
        before = dict(_states)
        for key in reading.asked.keys:
            _states[key] = _states.get(key, _State()).after(key in read, reading.taken_at)
        now = dict(_states)
    for key, state in now.items():
        old = before.get(key, _State())
        if state.unreadable and not old.unreadable:
            logger.warning("%s", CARD_TEXT.format(card=f'graphics card {key}'))
        elif old.unreadable and not state.unreadable:
            logger.info("The memory of a single program can be read again on graphics card %s.", key)


def cannot_be_read(key: Optional[str]) -> bool:
    """The card ``key`` must not be offered for Unreal now."""
    with _lock:
        state = _states.get(key)
    return state is not None and (state.unreadable or nvidia_smi.given_up())


def reset_for_tests() -> None:
    """Forget what the samples said. Test-only hook."""
    with _lock:
        _states.clear()
