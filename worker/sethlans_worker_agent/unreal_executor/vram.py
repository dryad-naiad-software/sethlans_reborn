# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
GPU memory reading for Unreal (Unreal foundation FR-WD-10):
the Unreal adapter on top of the GPU memory reader (``gpu_memory``).

One ``GpuMemoryReading`` feeds both the VRAM gate (FR-UE-21) and the
heartbeat's ``gpu_memory`` (FR-RT-16), so what the API shows is what the
gate decided on. The sampler thread lives in ``vram_sampler``.

* ``SETHLANS_UNREAL_VRAM_MB`` > 0 replaces the reader: one GPU of that
  size, ``used_mb=0``, no attribution, ``source="override"``, measuring
  nothing (``measures_card`` False). The reader is then never called and
  nothing is cut.
* Otherwise ``gpu_memory.reader.get_reader().read(sethlans_pids)``, cut to
  the Unreal cards in use (FR-GU-2): a card is kept when its ``card_key``
  address equals one of theirs (``identity.key_address`` integers); a card
  without a key is dropped; kept cards keep their ``index``; no card left
  gives ``None``. Where the reading asked per process (Linux),
  ``measures_process`` and ``measures_shared`` then count the kept cards only,
  and the whole reading goes to ``cards.unreal_memory`` first (UL-CARD-8).
  Only the sampler calls this, and the sampler runs only while Unreal is
  enabled, so with Unreal off no reader exists (NF-6).

The set of Unreal cards comes from ``cards.unreal_cards.current_usable(
cached_only=True)``: a card whose memory per process cannot be read stays in
the readings, so a job already running on it is measured to its end. It is
only not offered: claims and launches take ``unreal_cards.evaluate``, and the
heartbeat's payload is made from ``without_unread(reading, keep)``. On Vulkan the
cards of running claims stay in too, ticked or not (``_held_cards``). The set is read
after the reader returned (never under its lock): the cached card probe only,
never a probe or a wait on ``_probe_lock``; no cached probe is "cannot
decide". A decided set is reused for at most ``CARD_SET_MAX_AGE_S`` and only while
``capacity.rebuild.generation()`` is unchanged. "Cannot decide" (``None``)
or a failure (logged once) keeps the last decided set and is never cached;
before any decision the reading is ``None``. ``_set_lock`` is a leaf lock,
held only to read or replace the cached set.

The decided set also keeps those cards' screen marks (the cached probe's
``cards.screens`` marks; no screen read here), and each kept card of the
reading carries its mark in ``GpuMem.screen`` (``None`` when unknown or
before any decision), so the gate's ``job_card`` can break a size tie
(``card_order``) on the reading alone. The marks come from a cached probe
of any age, so after a monitor is moved only the preference lags; the gated
card is still the card the job renders on (its key is handed to the launch).

The decided set also keeps each card's kind (``shared.unreal.card_kind`` of the inventory card's vendor, device and
revision ids; a card without a vendor or device id has none), and each kept
card of the reading carries it in ``GpuMem.card_kind`` (``None`` when it has
none or before any decision), so the memory gate matches a card to its
machine result by the card's own kind on the reading alone.

``only_card(reading, key)`` keeps the one card a launch renders on
(FR-GU-11). ``taken_at`` is the time the sample started. Any failure
yields ``None``.
"""
import logging
import os
import threading
import time
from dataclasses import replace
from typing import Callable, Iterable, NamedTuple, Optional

import psutil

from sethlans_worker_agent.cards.identity import key_address
from sethlans_worker_agent.gpu_memory import reader as gpu_reader
from sethlans_worker_agent.gpu_memory.types import (  # also re-exported for the Unreal modules
    MAX_AGE_SECONDS, MAX_GPU_INDEX, MAX_NAME_LENGTH, MAX_REPORTED_GPUS, GpuMem, GpuMemoryReading)
from sethlans_worker_agent.unreal_executor import process_session
from shared.unreal.card_kind import card_kind

logger = logging.getLogger(__name__)

SOURCE_OVERRIDE = 'override'
CARD_SET_MAX_AGE_S = 5.0


class _Decided(NamedTuple):
    addresses: frozenset      # (domain, bus, device, function) of each Unreal card in use
    at: float
    generation: int
    screens: dict             # address -> True/False: the cards' known screen marks (never mutated)
    kinds: dict = {}          # address -> card kind of each card that has one (never mutated)


_set_lock = threading.Lock()  # leaf lock
_decided: Optional[_Decided] = None
_failure_logged = False


def sethlans_pids() -> frozenset:
    """The worker process, all its descendants (Blender, UE trees) and the members of the running launches.

    Outside Windows a member whose parent has ended is no descendant any more (UL-PROC-1).
    """
    # A pid reused between this snapshot and the counter collect (milliseconds) counts another process's
    # memory as ours: other_used_mb reads low and the gate admits more. Accepted for that window.
    try:
        me = psutil.Process(os.getpid())
        ours = [me.pid] + [child.pid for child in me.children(recursive=True)]
    except psutil.Error:
        ours = [os.getpid()]
    return process_session.live_pids().union(ours)


def _read_live(pids: Callable[[], frozenset]) -> Optional[GpuMemoryReading]:
    return gpu_reader.get_reader().read(pids)


def _current_cards():
    """The sampler thread never probes or waits for a probe (it would stall the 2 s fresh gate)."""
    from sethlans_worker_agent.cards import unreal_cards
    return unreal_cards.current_usable(cached_only=True)


def _held_cards() -> list:
    """On Vulkan the card choices of the running claims: a start's proof needs its card's readings also after somebody
    unticked it (UL-CARD-6). New claims take ticked cards only, whatever is in the readings."""
    from sethlans_worker_agent.unreal_executor import adapter_choice, system_table
    return list(adapter_choice.all_current()) if system_table.current().vulkan_cards else []


def _generation() -> int:
    from sethlans_worker_agent.capacity import rebuild
    return rebuild.generation()


def _note_failure() -> None:
    global _failure_logged
    with _set_lock:
        first, _failure_logged = not _failure_logged, True
    if first:
        logger.exception("Could not decide the Unreal cards in use; the last decided set stands.")


def unreal_card_set(clock: Callable[[], float] = time.monotonic, current: Callable = _current_cards,
                    generation: Callable[[], int] = _generation) -> Optional[frozenset]:
    """FR-GU-2: the addresses of the Unreal cards in use, or ``None`` before any decision.

    The check-then-store below is not atomic; it is safe only because the
    sampler thread is its sole caller (``take_reading``).
    """
    global _decided, _failure_logged
    now, gen = clock(), generation()
    with _set_lock:
        last = _decided
    if last is not None and last.generation == gen and 0 <= now - last.at < CARD_SET_MAX_AGE_S:
        return last.addresses
    try:
        found = current()
    except Exception:  # noqa: BLE001 - a failure keeps the last decided set
        _note_failure()
        found = None
    if found is None:
        return last.addresses if last is not None else None
    keyed = [(key_address(card.key), card) for card in [*found[0], *_held_cards()]]
    addresses = frozenset(address for address, _card in keyed if address is not None)
    screens = {address: card.screen for address, card in keyed
               if address is not None and isinstance(getattr(card, 'screen', None), bool)}
    kinds = {address: kind for address, kind in ((address, _kind_of(card)) for address, card in keyed)
             if address is not None and kind is not None}
    with _set_lock:
        _decided, _failure_logged = _Decided(addresses, now, gen, screens, kinds), False
    return addresses


def _kind_of(card):
    """The inventory card's kind, ``None`` without a vendor or device id."""
    return card_kind(getattr(card, 'vendor_id', None), getattr(card, 'device_id', None),
                     getattr(card, 'revision_id', None))


def screen_marks() -> dict:
    """``{address: True/False}`` of the last decided Unreal cards; unknown marks are left out."""
    with _set_lock:
        return dict(_decided.screens) if _decided is not None else {}


def card_kinds() -> dict:
    """``{address: card kind}`` of the last decided Unreal cards; a card without a kind is left out."""
    with _set_lock:
        return dict(_decided.kinds) if _decided is not None else {}


def with_screens(reading: Optional[GpuMemoryReading], screens: dict,
                 kinds: Optional[dict] = None) -> Optional[GpuMemoryReading]:
    """The reading with each card's screen mark (the card-order tie rule) and card kind; ``None`` when unknown."""
    if reading is None:
        return None
    kinds = kinds or {}
    gpus = tuple(replace(gpu, screen=screens.get(key_address(gpu.card_key)), card_kind=kinds.get(key_address(gpu.card_key)))
                 for gpu in reading.gpus)
    return replace(reading, gpus=gpus)


def cut_to_cards(reading: Optional[GpuMemoryReading], addresses: Optional[frozenset]) -> Optional[GpuMemoryReading]:
    """The reading's cards whose key address is in ``addresses``; ``None`` when none is left."""
    if reading is None or addresses is None:
        return None
    gpus = tuple(gpu for gpu in reading.gpus if key_address(gpu.card_key) in addresses)
    if not gpus:
        return None
    if reading.asked is None:
        return replace(reading, gpus=gpus)
    outside = reading.per_pid_shared or {}
    return replace(reading, gpus=gpus, measures_process=all(gpu.sethlans_used_mb is not None for gpu in gpus),
                   measures_shared=all(gpu.card_key in outside for gpu in gpus))


def without_unread(reading: Optional[GpuMemoryReading], keep: Iterable[str] = ()) -> Optional[GpuMemoryReading]:
    """The reading's cards that may be offered for Unreal now (UL-CARD-8, UL-CARD-1); ``None`` when none is left.

    ``keep``: card keys that are never left out (the cards running jobs hold), compared by address.
    """
    from sethlans_worker_agent.cards import unreal_memory, vulkan_state
    from sethlans_worker_agent.unreal_executor import tested_makes
    if reading is None or reading.asked is None:
        return reading
    refused = {key_address(key) for key in tested_makes.refused_cards()}
    kept = {key_address(key) for key in keep} - {None}  # an unreadable key matches nothing
    addresses = {key_address(gpu.card_key) for gpu in reading.gpus
                 if not unreal_memory.cannot_be_read(gpu.card_key) and not vulkan_state.left_out(gpu.card_key)} - refused
    return cut_to_cards(reading, frozenset(addresses | kept))


def only_card(reading: Optional[GpuMemoryReading], key: Optional[str]) -> Optional[GpuMemoryReading]:
    """FR-GU-11: the reading with only the card ``key``; ``None`` (no sample) when it lacks that card."""
    address = key_address(key)
    if reading is None or address is None:
        return None
    gpus = tuple(gpu for gpu in reading.gpus if key_address(gpu.card_key) == address)
    return replace(reading, gpus=gpus) if gpus else None


def _note_unread_cards(reading: GpuMemoryReading) -> None:
    from sethlans_worker_agent.cards import unreal_memory
    unreal_memory.note(reading)


def take_reading(override_mb: int, clock: Callable[[], float] = time.monotonic,
                 read: Optional[Callable] = None,
                 pids: Callable[[], frozenset] = sethlans_pids,
                 cards: Optional[Callable[[], Optional[frozenset]]] = None) -> Optional[GpuMemoryReading]:
    """One reading, or None when there is no usable source. Never raises.

    ``cards``: the addresses of the Unreal cards in use (``unreal_card_set`` when None).
    """
    try:
        taken_at = clock()
        if override_mb > 0:
            return GpuMemoryReading(taken_at, SOURCE_OVERRIDE, (GpuMem(0, '', override_mb, 0, None, None),))
        reading = (read or _read_live)(pids)
        if reading is None:
            return None
        reading = replace(reading, taken_at=taken_at)
        _note_unread_cards(reading)
        cut = cut_to_cards(reading, (cards or unreal_card_set)())
        return with_screens(cut, screen_marks(), card_kinds())
    except Exception:  # noqa: BLE001 - any failure means "no reading"
        logger.exception("GPU memory reading failed.")
        return None


def to_payload(reading: Optional[GpuMemoryReading],
               now: Optional[float] = None) -> Optional[dict]:
    """The heartbeat ``gpu_memory`` value (FR-RT-16 shape, ``schema`` 1), or None."""
    if reading is None:
        return None
    now = time.monotonic() if now is None else now
    age = int(min(max(0.0, now - reading.taken_at), MAX_AGE_SECONDS))
    gpus = []
    for gpu in reading.gpus:
        if 0 <= gpu.index <= MAX_GPU_INDEX and len(gpus) < MAX_REPORTED_GPUS:
            gpus.append({
                'index': gpu.index, 'name': gpu.name[:MAX_NAME_LENGTH],
                'total_mb': gpu.total_mb, 'used_mb': gpu.used_mb,
                'sethlans_used_mb': gpu.sethlans_used_mb, 'other_used_mb': gpu.other_used_mb,
                'card_key': gpu.card_key,
            })
    return {'schema': 1, 'source': reading.source, 'age_s': age,
            'capabilities': {'card': bool(reading.measures_card), 'process': bool(reading.measures_process),
                             'shared': bool(reading.measures_shared)},
            'gpus': gpus}


def reset_for_tests() -> None:
    """Forget the decided set of Unreal cards. Test-only hook."""
    global _decided, _failure_logged
    with _set_lock:
        _decided, _failure_logged = None, False
