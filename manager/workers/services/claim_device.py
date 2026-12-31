# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which graphics card or processor a job was claimed for (#881).

The worker names the device it reserved in every claim: ``{"kind": "gpu", "card_keys": [...]}`` or
``{"kind": "cpu", "card_keys": []}``.  :func:`device_of_claim` turns it into what ``Job.claim_device`` keeps,
with the name and model of each card as the worker reported them before.  The device is only information: one
that cannot be used is not kept and never refuses the claim.

Each claim replaces the value; nothing else touches it, so it is read through :func:`rendered_on` only, which
knows when it says nothing.
"""

import logging

from ..card_keys import is_card_key
from ..constants import Renderer, RenderEngine
from ..constants_worker import DeviceUnknown
from ..models import JobStatus
from ..renderers.unreal_machine import stored_card_kind

logger = logging.getLogger(__name__)

GPU, CPU = 'gpu', 'cpu'
# As many cards as a machine reports at most.
MAX_CARDS = 16
_FIELDS = {'kind', 'card_keys'}
# The graphics driver chooses their card, not the reservation, also in a processor slot (#251).
_CARD_NOT_TIED = (RenderEngine.EEVEE, RenderEngine.WORKBENCH)
PROCESSOR = 'Processor'


def _valid(device):
    if not isinstance(device, dict) or set(device) != _FIELDS:
        return False
    kind, keys = device['kind'], device['card_keys']
    if not isinstance(keys, list) or len(keys) > MAX_CARDS:
        return False
    if kind == CPU:
        return not keys
    return kind == GPU and bool(keys) and all(map(is_card_key, keys)) and len(set(keys)) == len(keys)


def _card_name(worker, key):
    status = worker.card_status if isinstance(worker.card_status, dict) else {}
    cards = status.get('cards')
    for card in cards if isinstance(cards, list) else ():
        if isinstance(card, dict) and card.get('key') == key:
            return card.get('name') or None
    return None


def device_of_claim(worker, device, job_id):
    """What ``Job.claim_device`` keeps of the claim's ``device``; ``None`` when it was not sent or is unusable."""
    if device is None:
        return None
    if not _valid(device):
        logger.warning("Job %s: worker '%s' sent an unusable device with its claim; not kept: %.200r",
                       job_id, worker.name, device)
        return None
    return {'kind': device['kind'], 'cards': [
        {'key': key, 'card_kind': stored_card_kind(worker, key), 'name': _card_name(worker, key)}
        for key in device['card_keys']]}


def _text(device):
    """The device in words; ``None`` when a card's name is not known."""
    if device['kind'] == CPU:
        return PROCESSOR
    names = [card['name'] for card in device['cards']]
    if None in names:
        return None
    counts = {name: names.count(name) for name in names}
    return ' + '.join(name if count == 1 else f'{count} x {name}' for name, count in counts.items())


def rendered_on(status, started_at, renderer, render_engine, device):
    """``(text, reason)``: what a job with these column values renders or rendered on, or why that is not said.

    ``(None, None)`` for a job that has not started; its ``claim_device`` may be left from an earlier try.
    """
    if status == JobStatus.QUEUED or started_at is None:
        return None, None
    if renderer == Renderer.BLENDER and render_engine in _CARD_NOT_TIED:
        return None, DeviceUnknown.NOT_KNOWN
    if device is None:
        return None, DeviceUnknown.NOT_RECORDED
    text = _text(device)
    return (text, None) if text else (None, DeviceUnknown.NOT_KNOWN)
