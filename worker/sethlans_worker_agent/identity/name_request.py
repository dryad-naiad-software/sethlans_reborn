# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's name request (worker management WM-NM-5).

A name request ``{"seq", "name"}`` is saved as ``name_request`` in
``config.json``. A new request takes ``name_request_last_seq + 1`` and is
written with that counter in one ``config_store.set_many`` that expects the
counter unchanged (retried when another writer moved it), so seqs only grow
for this install and a newer request replaces an older unanswered one.
"""
import logging

from shared.worker_identity import MAX_SEQ, request_from, seq_is_valid
from shared.worker_names import NAME_RULE_MESSAGE, clean_worker_name
from sethlans_worker_agent import config_store

logger = logging.getLogger(__name__)

REQUEST_KEY = "name_request"
LAST_SEQ_KEY = "name_request_last_seq"
MAX_TRIES = 5


class NameRequestError(ValueError):
    """The name breaks the rule, or the request could not be saved."""


def check_name(value) -> str:
    """The cleaned name (WM-NM-3), or :class:`NameRequestError` with the rule's message."""
    cleaned = clean_worker_name(value)
    if cleaned is None:
        raise NameRequestError(NAME_RULE_MESSAGE)
    return cleaned


def last_seq(data: dict) -> int:
    """The counter as stored: a valid seq, else 0; never below the pending request's seq."""
    stored = data.get(LAST_SEQ_KEY)
    counter = stored if seq_is_valid(stored) else 0
    pending = request_from(data)
    return max(counter, pending["seq"]) if pending else counter


def create_request(name: str) -> dict:
    """Save a request for ``name`` (already cleaned) and return it. Raises ``ConfigReadError``,
    ``ConfigLockTimeoutError``, ``OSError`` or :class:`NameRequestError`."""
    for _ in range(MAX_TRIES):
        data = config_store.load_strict()
        stored = data.get(LAST_SEQ_KEY)
        seq = last_seq(data) + 1
        if seq > MAX_SEQ:
            raise NameRequestError("The name request counter is used up.")
        request = {"seq": seq, "name": name}
        try:
            config_store.set_many(
                [(REQUEST_KEY, request), (LAST_SEQ_KEY, seq)],
                expect={LAST_SEQ_KEY: lambda value, was=stored: value == was},
            )
        except config_store.ConfigChangedError:
            continue
        logger.info("Worker: a name request (seq %d) was saved.", seq)
        return request
    raise NameRequestError("The worker's settings keep changing; try again.")
