# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The benchmark in the heartbeat (BM-3, BM-14, BM-19).

``add_to(payload, registration)`` puts ``benchmark_settings_sig`` (the live settings signature, BM-2) into
a heartbeat; nothing on the registration heartbeat, which is sent before the worker has a profile.
``handle_answer(answer)`` reads ``benchmarks`` (the worker's stored rows) and ``benchmark_epoch`` from the
answer of an accepted worker, keeps them (``due.record_answer``) and gives the capacity the devices they
clear (``refresh_cleared``). Neither ever raises: a heartbeat must not fail for a benchmark.
"""
import logging
from typing import List

from sethlans_worker_agent.benchmark import devices as live_devices, due

logger = logging.getLogger(__name__)

_ROW_TEXTS = ('device_key', 'identity', 'settings_sig')
_STATUSES = frozenset({'done', 'failed'})
MAX_ROWS = 64


def _capacity():
    from sethlans_worker_agent import job_processor
    return job_processor.get_worker_capacity()


def add_to(payload: dict, registration: bool = False) -> None:
    """Add ``benchmark_settings_sig`` to a periodic heartbeat; left out when there is no profile yet."""
    if registration:
        return
    try:
        capacity = _capacity()
        if capacity is not None:
            payload['benchmark_settings_sig'] = due.settings_signature(capacity.profile)
    except Exception:  # noqa: BLE001 - the heartbeat goes without it
        logger.exception("The benchmark settings signature could not be added to the heartbeat.")


def _rows_of(raw) -> List[dict]:
    """The well-formed rows of the answer; anything else is dropped."""
    if not isinstance(raw, list):
        return []
    rows = []
    for row in raw[:MAX_ROWS]:
        if (isinstance(row, dict) and all(isinstance(row.get(name), str) for name in _ROW_TEXTS)
                and row.get('status') in _STATUSES):
            rows.append({name: row[name] for name in (*_ROW_TEXTS, 'status')})
    kept = raw[:MAX_ROWS]
    if len(rows) != len(kept):
        logger.warning("The manager's benchmark rows had %d malformed entries; they were ignored.", len(kept) - len(rows))
    return rows


def refresh_cleared() -> None:
    """Give the capacity the devices the stored rows clear, for the live profile's signature (BM-10)."""
    capacity = _capacity()
    if capacity is None:
        return
    profile = capacity.profile
    capacity.set_cleared(due.settings_signature(profile), due.cleared_keys(live_devices.live_devices(profile)))


def handle_answer(answer) -> None:
    """Keep the answer's rows and epoch and refresh the gate. A pending worker's answer has neither: no rows."""
    try:
        epoch = answer.get('benchmark_epoch') if isinstance(answer, dict) else None
        valid_epoch = epoch if isinstance(epoch, int) and not isinstance(epoch, bool) and epoch >= 0 else None
        due.record_answer(_rows_of(answer.get('benchmarks')) if isinstance(answer, dict) else [], valid_epoch)
        refresh_cleared()
    except Exception:  # noqa: BLE001 - the heartbeat's other work goes on
        logger.exception("The benchmark part of the heartbeat answer could not be read.")
