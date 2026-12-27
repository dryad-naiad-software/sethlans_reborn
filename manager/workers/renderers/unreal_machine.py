# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Per-machine Unreal memory results (Unreal per-machine memory test
FR-MT-K-3, FR-MT-T-1).

``worker_kinds(worker)`` gives the card kinds a worker is eligible for:
the first ``MAX_KINDS_PER_WORKER`` sorted distinct kinds of the cards in
its stored ``card_status.cards`` that are ``ticked`` true, in state
``ok``, are not among the cards the worker stopped offering for Unreal
(``unreal_capabilities.stopped_cards``) and have a kind (a vendor and a
device id).  The stored report is
self-reported and already reduced by ``views.heartbeat_cards``; anything
not in that shape counts as no card here.

A **pair** is (key, worker, card kind); its current record gives its
state as one SQL ``Case`` (:func:`pair_state_case`).  The poll
(:func:`machine_poll_q`) offers a render job only to a worker with a
current, not stale, valid (UP-7) ``fits`` record of the job's key for one
of its kinds (:func:`fits_exists`), an audio job the same for its submission's piece
key, a pilot only to its target worker, and ``shots`` jobs to every
worker.  A worker without a live card reading has no kinds.
"""

from django.db.models import Case, Exists, F, OuterRef, Q, TextField, Value, When

from shared.unreal.card_kind import card_kind
from shared.unreal.unc import shares_match

from ..constants import UnrealKind
from ..models import JobStatus, UnrealMeasurement
from ..models.workers import reports_share_reachable
from ..services.machine_reference import valid_q
from .unreal_shot_system import not_bound_elsewhere_q

# At most this many kinds per worker, so a changing revision id cannot
# grow the number of pilots a worker gets.
MAX_KINDS_PER_WORKER = 4
_OK = 'ok'
_ACTIVE = (JobStatus.QUEUED, JobStatus.RENDERING)

# Pair states.
FITS, DOES_NOT_FIT, TESTING = 'fits', 'does_not_fit', 'testing'
FAILED, RETEST_DUE, NOT_TRIED = 'failed', 'retest_due', 'not_tried'

# References from a Job query to its own key columns (render jobs), and to
# its submission's piece key (audio jobs).
JOB_KEY_REFS = (
    OuterRef('asset_id'),
    OuterRef('asset__project__unreal_overrides_sha256'),
    OuterRef('unreal_target_sha256'),
)
AUDIO_KEY_REFS = (
    OuterRef('asset_id'),
    OuterRef('asset__project__unreal_overrides_sha256'),
    OuterRef('sequence_submission__piece_target_sha256'),
)
PIECE_TARGET = '_unreal_piece_target'


def _stopped_cards(worker):
    """The keys of the cards the worker stopped offering for Unreal until its restart."""
    caps = getattr(worker, 'unreal_capabilities', None)
    keys = caps.get('stopped_cards') if isinstance(caps, dict) else None
    return frozenset(keys) if isinstance(keys, list) else frozenset()


def refused_assets(worker) -> tuple:
    """The ids of the assets whose jobs the worker reports to refuse until its restart."""
    caps = getattr(worker, 'unreal_capabilities', None)
    refused = caps.get('refused_assets') if isinstance(caps, dict) else None
    return tuple(refused) if isinstance(refused, list) else ()


def refuses_asset(worker, asset_id) -> bool:
    """Whether the worker reports that it refuses the jobs of ``asset_id`` until its restart."""
    return asset_id in refused_assets(worker)


def _card_kind_of(card, stopped):
    """The card kind of a stored card that is ticked, ``ok`` and not in ``stopped``, else ``None``."""
    if not isinstance(card, dict) or card.get('ticked') is not True or card.get('state') != _OK:
        return None
    if card.get('key') in stopped:
        return None
    return card_kind(card.get('vendor_id'), card.get('device_id'), card.get('revision_id'))


def worker_kinds(worker) -> tuple:
    """The first four sorted distinct kinds of the worker's ticked ``ok`` cards it still offers for Unreal."""
    status = worker.card_status
    cards = status.get('cards') if isinstance(status, dict) else None
    if not isinstance(cards, list):
        return ()
    stopped = _stopped_cards(worker)
    kinds = {_card_kind_of(card, stopped) for card in cards} - {None}
    return tuple(sorted(kinds)[:MAX_KINDS_PER_WORKER])


def stored_card_kind(worker, card_key):
    """The card kind of the worker's stored card ``card_key`` (whatever its tick or state), else ``None``.

    The kind is the card's identity (FR-MT-V-3's cross-check), so a card
    un-ticked since its job started still has it.
    """
    status = worker.card_status
    cards = status.get('cards') if isinstance(status, dict) else None
    for card in cards if isinstance(cards, list) else ():
        if isinstance(card, dict) and card.get('key') == card_key:
            return card_kind(card.get('vendor_id'), card.get('device_id'), card.get('revision_id'))
    return None


def reading_measures_card(gpu_memory):
    """Whether a stored ``gpu_memory`` is a live card reading (gpu-memory-reader, FR-GH-4).

    True only when ``capabilities.card is True`` as the heartbeat stored it
    (FR-GH-2 forces it false for the override and for an empty reading).
    """
    reading = gpu_memory if isinstance(gpu_memory, dict) else {}
    capabilities = reading.get('capabilities')
    return isinstance(capabilities, dict) and capabilities.get('card') is True


def measures_card(worker):
    """Whether the worker's stored ``gpu_memory`` is a live card reading (FR-GH-4)."""
    return reading_measures_card(worker.gpu_memory)


def reports_shared(worker):
    """UP-9, UP-10: whether the worker's stored ``gpu_memory`` says its reader measures shared memory."""
    reading = worker.gpu_memory if isinstance(worker.gpu_memory, dict) else {}
    capabilities = reading.get('capabilities')
    return isinstance(capabilities, dict) and capabilities.get('shared') is True


def pair_card(worker, kind):
    """``(stored GPU reading, stored card)`` of the worker's first ticked ``ok`` card of ``kind`` (UP-2).

    Each is ``{}`` when not stored: no such card, or no reading entry for its key.
    """
    status = worker.card_status
    cards = status.get('cards') if isinstance(status, dict) else None
    reading = worker.gpu_memory if isinstance(worker.gpu_memory, dict) else {}
    stopped = _stopped_cards(worker)
    for card in cards if isinstance(cards, list) else ():
        if _card_kind_of(card, stopped) != kind:
            continue
        for gpu in reading.get('gpus') or ():
            if isinstance(gpu, dict) and card.get('key') is not None and gpu.get('card_key') == card.get('key'):
                return gpu, card
        return {}, card
    return {}, {}


def pair_card_total(worker, kind):
    """UP-2: the pair's card size in MB (``total_mb`` of its first ticked ``ok`` card), else ``None``."""
    total = pair_card(worker, kind)[0].get('total_mb')
    return total if isinstance(total, int) and not isinstance(total, bool) else None


def eligible_kinds(worker) -> tuple:
    """The worker's kinds, or none without a live card reading."""
    return worker_kinds(worker) if measures_card(worker) else ()


def serves_build(worker, build, share) -> bool:
    """The worker reports ``build`` and the manager's ``share`` as reachable (activity and age aside)."""
    return bool(share) and worker.has_unreal_build(build) and reports_share_reachable(worker.unreal_capabilities, share)


def could_serve_build(worker, build, share) -> bool:
    """The worker reports ``build`` and is set to the manager's ``share``, whether or not it reaches it right now.

    What a worker reports about its configuration; the share's reachability and the card reading are missing for a
    moment after every restart and every network fault.
    """
    caps = worker.unreal_capabilities
    return bool(share) and worker.has_unreal_build(build) and shares_match(caps.get('share', ''), share)


def current_records(asset, overrides, target):
    """The current records of one key; each argument is a value or an ``OuterRef``."""
    return UnrealMeasurement.objects.filter(
        asset=asset, overrides_sha256=overrides, target_sha256=target, current=True,
    )


def fits_records(refs):
    """The key's current, not stale, valid (UP-7) ``fits`` records (any worker)."""
    return current_records(*refs).filter(valid_q(), verdict=FITS, stale_reason='')


def fits_exists(refs, worker, kinds):
    """``Exists`` of a fits record of the key for ``worker`` and one of ``kinds`` (FR-MT-T-1)."""
    return Exists(fits_records(refs).filter(worker=worker, card_kind__in=list(kinds)))


# Every pair state, once (``MachineStateEnum`` in the schema, drf_config).
PAIR_STATES = (FITS, DOES_NOT_FIT, TESTING, FAILED, RETEST_DUE, NOT_TRIED)


def second_test_ended_q(prefix=''):
    """A second memory test (texture streaming on, #732) that ended without a verdict.

    Its pair does not fit: the first test's result counts, whatever ended the second one (a failure, a
    cancel, a deleted job).  Nothing is stored for it, so every reader of the raw verdict uses this condition.
    """
    return Q(**{f'{prefix}streaming_forced': True, f'{prefix}verdict': '', f'{prefix}stale_reason': ''}) & ~Q(
        **{f'{prefix}pilot_job__status__in': _ACTIVE})


def pair_state_case(prefix=''):
    """The pair state of a current record (or one reached through ``prefix``).

    A reference-derived record whose reference is no longer valid (UP-7) is ``retest_due``.  A second
    test that ended without a verdict is ``does_not_fit`` (:func:`second_test_ended_q`).
    """
    return Case(
        When(~Q(**{f'{prefix}stale_reason': ''}) | ~valid_q(prefix), then=Value(RETEST_DUE)),
        When(**{f'{prefix}verdict': FITS}, then=Value(FITS)),
        When(**{f'{prefix}verdict': DOES_NOT_FIT}, then=Value(DOES_NOT_FIT)),
        When(**{f'{prefix}pilot_job__status__in': _ACTIVE}, then=Value(TESTING)),
        When(second_test_ended_q(prefix), then=Value(DOES_NOT_FIT)),
        default=Value(FAILED), output_field=TextField(),
    )


def live_pilot():
    """A pilot whose record is current and was created under the project's current CVars."""
    return Exists(UnrealMeasurement.objects.filter(
        pilot_job=OuterRef('pk'), current=True,
        overrides_sha256=OuterRef('asset__project__unreal_overrides_sha256'),
    ))


def machine_poll_q(worker):
    """FR-MT-T-1: the Unreal kinds a poll offers ``worker`` (``None``: a non-worker caller)."""
    shots = Q(unreal_kind=UnrealKind.SHOTS)
    pilot = Q(unreal_kind=UnrealKind.PILOT) & live_pilot()
    if worker is None:
        return (shots
                | (Q(unreal_kind=UnrealKind.RENDER) & Exists(fits_records(JOB_KEY_REFS)))
                | (Q(unreal_kind=UnrealKind.AUDIO) & Exists(fits_records(AUDIO_KEY_REFS)))
                | (pilot & Q(target_worker__isnull=False)))
    kinds = eligible_kinds(worker)
    if not kinds:
        return shots
    return (shots
            | (Q(unreal_kind=UnrealKind.RENDER) & not_bound_elsewhere_q(worker)
               & fits_exists(JOB_KEY_REFS, worker, kinds))
            | (Q(unreal_kind=UnrealKind.AUDIO) & fits_exists(AUDIO_KEY_REFS, worker, kinds))
            | (pilot & Q(target_worker=worker)))


def piece_target_annotation():
    """``annotate()`` kwargs: an audio job's piece key target, read with the job (no query per row)."""
    return {PIECE_TARGET: F('sequence_submission__piece_target_sha256')}
