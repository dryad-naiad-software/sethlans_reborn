# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a worker stopped offering for Unreal, and when it was last ready for it (#751).

Both come from the untrusted Unreal keys of a heartbeat; ``heartbeat_unreal``
validates the rest of the report.
"""

import logging
import threading
import time

from shared.unreal.worker_report import MAX_REFUSED_ASSETS

from ..card_keys import is_pci_card_key
from ..renderers.unreal_machine import measures_card
from ..strict_json import _int_in

logger = logging.getLogger(__name__)

MAX_STOPPED_CARDS = 16
MAX_ASSET_ID = 2 ** 31 - 1
# The WARNING for a list that empties the report, at most once per this many seconds per worker (per process).
WARNING_SECONDS = 3600
_warned = {}
_warned_lock = threading.Lock()


def _warn(worker, key):
    now, pk = time.monotonic(), getattr(worker, 'pk', None)
    with _warned_lock:
        last = _warned.get(pk)
        if last is not None and now - last < WARNING_SECONDS:
            return
        _warned[pk] = now
    logger.warning("The Unreal report of worker %s has an unusable %s list, so the worker gets no Unreal work "
                   "(logged at most once an hour per worker).", getattr(worker, 'name', '?'), key)


def not_offered(raw, worker=None):
    """What the worker stopped offering until its restart, for the keys it sent; ``None`` when a list is bad.

    ``stopped_cards``: card keys it no longer renders Unreal on; ``refused_assets``: the ids of the
    assets whose jobs it refuses.  A single bad entry is dropped; a list that is no list, or too long,
    makes the whole report unusable, so the worker is not counted for work it may not take.
    """
    found = {}
    for key, limit, valid in (('stopped_cards', MAX_STOPPED_CARDS, is_pci_card_key),
                              ('refused_assets', MAX_REFUSED_ASSETS, lambda value: _int_in(value, 1, MAX_ASSET_ID))):
        if key not in raw:
            continue
        entries = raw[key]
        if not isinstance(entries, list) or len(entries) > limit:
            _warn(worker, key)
            return None
        found[key] = sorted({entry for entry in entries if valid(entry)})
    return found


def note_ready(worker, data):
    """Set ``unreal_ready_at`` when this heartbeat reports the share reachable and a measured card; the fields to save.

    Never cleared: how old it is says how long the worker has not been able to render Unreal jobs.  A key the
    heartbeat did not send says nothing (a worker leaves ``gpu_memory`` out while it has no reading).
    """
    if 'unreal_capabilities' not in data or 'gpu_memory' not in data:
        return []
    if worker.unreal_capabilities.get('share_reachable') is not True or not measures_card(worker):
        return []
    worker.unreal_ready_at = worker.last_seen
    return ['unreal_ready_at']
