# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's identity in the heartbeat (worker management WM-NM-5, WM-NM-6, WM-ID-4, WM-NM-1).

``add_to(payload, registration=...)`` puts the pending ``name_request`` into
a heartbeat and, for the registration heartbeat, the ``machine_id``. It never
raises: a settings file that cannot be read only means the heartbeat goes
without them.

``handle_answer(answer)`` reads the manager's answer:

* ``uuid`` refreshes the stored ``worker_uuid`` (shape checked first);
* ``name`` is stored as ``worker_name`` when it changed;
* ``name_request_result`` ``{"seq", "result"}``: when it names the pending
  request's seq the request is cleared (a compare-and-set on ``name_request``,
  so a newer request stays); on ``stale`` the counter is raised past the row's
  ``name_request_seq``. When the clear fails, the name, uuid and counter are
  still written, separately.

The last result is kept in memory for the worker page (:func:`last_result`).
Nothing here logs the machine id.
"""
import logging
import threading
from typing import Optional

from shared.worker_identity import is_canonical_uuid, request_from, seq_is_valid
from shared.worker_names import is_clean_name
from sethlans_worker_agent import config_store, manager_state
from sethlans_worker_agent.identity import name_request, snapshot

logger = logging.getLogger(__name__)

MAX_TRIES = 3
RESULTS = frozenset({"applied", "stale", "taken", "invalid"})
_STORE_ERRORS = (config_store.ConfigReadError, config_store.ConfigLockTimeoutError, OSError)

_lock = threading.Lock()
_last_result: Optional[dict] = None


def last_result() -> Optional[dict]:
    """The last ``{"seq", "result"}`` the manager answered (``None`` before any), for the worker page."""
    with _lock:
        return dict(_last_result) if _last_result else None


def add_to(payload: dict, registration: bool = False) -> None:
    """Add ``name_request`` (when one is pending) and, when ``registration``, ``machine_id`` to ``payload``."""
    try:
        if registration:
            payload["machine_id"] = snapshot.machine_id()
        request = request_from(config_store.load_strict())
    except _STORE_ERRORS as error:
        logger.warning("Worker: the heartbeat goes without its identity: %s", error)
        return
    if request is not None:
        payload["name_request"] = request


def _result_of(answer: dict) -> Optional[dict]:
    result = answer.get("name_request_result")
    if (isinstance(result, dict) and seq_is_valid(result.get("seq")) and result.get("result") in RESULTS):
        row_seq = result.get("name_request_seq")
        return {"seq": result["seq"], "result": result["result"],
                "row_seq": row_seq if seq_is_valid(row_seq) else None}
    if result is not None:
        logger.warning("Worker: ignoring a malformed name request result from the manager.")
    return None


def _changes(answer: dict, data: dict) -> list:
    """The ``worker_uuid`` and ``worker_name`` pairs the answer changes, shapes checked."""
    pairs = []
    answered_uuid = answer.get("uuid")
    if answered_uuid is not None:
        if not is_canonical_uuid(answered_uuid):
            logger.error("Worker: the manager's answer has a worker uuid of the wrong shape; ignored.")
        elif answered_uuid != data.get("worker_uuid"):
            pairs.append(("worker_uuid", answered_uuid))
    answered_name = answer.get("name")
    if answered_name is not None:
        if not is_clean_name(answered_name):
            logger.error("Worker: the manager's answer has a worker name that breaks the rule; ignored.")
        elif answered_name != data.get("worker_name"):
            pairs.append(("worker_name", answered_name))
    return pairs


def _extra(result: Optional[dict], data: dict):
    """``(pairs, expect)`` the name request result adds: clear the answered request, raise the counter on ``stale``."""
    pairs, expect = [], {}
    pending = request_from(data)
    if result is None:
        return pairs, expect
    if pending is not None and pending["seq"] == result["seq"]:
        pairs.append((name_request.REQUEST_KEY, None))
        expect[name_request.REQUEST_KEY] = lambda value, was=data.get(name_request.REQUEST_KEY): value == was
    if result["result"] == "stale" and result["row_seq"] is not None:
        counter = name_request.last_seq(data)
        if result["row_seq"] > counter:
            pairs.append((name_request.LAST_SEQ_KEY, result["row_seq"]))
            expect[name_request.LAST_SEQ_KEY] = lambda value, was=data.get(name_request.LAST_SEQ_KEY): value == was
    return pairs, expect


def _save(pairs: list, expect=None) -> bool:
    """One ``set_many``; ``False`` when ``expect`` failed (nothing written); other failures are logged."""
    if not pairs:
        return True
    try:
        config_store.set_many(pairs, expect=expect or None)
    except config_store.ConfigChangedError:
        return False
    except _STORE_ERRORS as error:
        logger.warning("Worker: the manager's answer could not be saved: %s", error)
    return True


def handle_answer(answer) -> None:
    """Store what a heartbeat answer says about this worker's uuid, name and name request.

    Also takes the manager's view of the worker (approval, disabled) for the worker page (WM-PA-4).
    """
    global _last_result
    if not isinstance(answer, dict):
        return
    manager_state.update_from_answer(answer)
    result = _result_of(answer)
    if result is not None:
        with _lock:
            _last_result = {"seq": result["seq"], "result": result["result"]}
    basic = []
    for _attempt in range(MAX_TRIES):
        try:
            data = config_store.load_strict()
        except _STORE_ERRORS as error:
            logger.warning("Worker: the manager's answer could not be applied: %s", error)
            return
        basic = _changes(answer, data)
        extra, expect = _extra(result, data)
        if _save(basic + extra, expect):
            return
    _save(basic)  # the request could not be cleared; the name and uuid are still stored (WM-NM-6)
