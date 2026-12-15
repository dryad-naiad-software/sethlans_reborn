# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Manager calls of the Blender benchmark (BM-3a, BM-9).

``api_handler`` is frozen; this module reuses its base URL, auth headers, pinned session and the
``api_extras`` answer handling by import, like ``api_extras`` does.

* ``post_report(body)``: ``POST heartbeat/benchmark/``; the outcome is one of ``reported`` (200),
  ``stale`` (409 ``stale_epoch``: the result is dropped), ``rejected`` (any other 4xx but 401/403: the
  device is parked) or ``unsent`` (5xx, a network error or an authentication failure, after the retries).
  Never raises.
* ``get_default_version()``: the manager's default Blender version from ``GET manager-defaults/``, or None.
"""
import logging
import time
from dataclasses import dataclass
import threading
from typing import Callable, Optional

import requests

from sethlans_worker_agent import config
from sethlans_worker_agent.api_auth import get_auth_headers, handle_auth_response
from sethlans_worker_agent.api_extras import _detail
from sethlans_worker_agent.tls_adapter import get_session

logger = logging.getLogger(__name__)

ATTEMPTS = 3
BACKOFF_SECONDS = (2.0, 8.0)
TIMEOUT_SECONDS = 15
STALE_EPOCH = 'stale_epoch'


@dataclass(frozen=True)
class ReportOutcome:
    outcome: str  # 'reported' | 'stale' | 'rejected' | 'unsent'
    status_code: Optional[int] = None
    detail: str = ''


def _url(path: str) -> str:
    return f"{config.MANAGER_API_URL}{path}"


def _classify(response) -> Optional[ReportOutcome]:
    code = response.status_code
    if code == 200:
        return ReportOutcome('reported', code)
    if code in (401, 403):  # about this worker's token, not the body: nothing is parked for it
        handle_auth_response(response)
        return ReportOutcome('unsent', code, 'authentication failed')
    if code == 409:
        detail = _detail(response)
        return ReportOutcome('stale' if STALE_EPOCH in detail else 'rejected', code, detail)
    if 400 <= code < 500:
        return ReportOutcome('rejected', code, _detail(response))
    return None  # 5xx: retried


def post_report(body: dict, stop: Optional[threading.Event] = None,
                sleep: Callable[[float], None] = time.sleep) -> ReportOutcome:
    """Send one benchmark report with the standard retries (5xx and network errors).

    The retries back off with ``stop.wait`` and end once ``stop`` (the shutdown event) is set; without it
    they use ``sleep``.
    """
    last = ReportOutcome('unsent')
    for attempt in range(ATTEMPTS):
        try:
            response = get_session().request('post', _url('heartbeat/benchmark/'), json=body,
                                             headers=get_auth_headers(), timeout=TIMEOUT_SECONDS)
            result = _classify(response)
            if result is not None:
                return result
            last = ReportOutcome('unsent', response.status_code, _detail(response))
        except requests.exceptions.RequestException as exc:
            last = ReportOutcome('unsent', None, f"{type(exc).__name__}: {exc}"[:500])
        if attempt + 1 < ATTEMPTS:
            logger.warning("The benchmark report failed (%s); retrying.", last.detail or last.status_code)
            delay = BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)]
            if stop is not None:
                if stop.wait(delay):
                    break
            else:
                sleep(delay)
    return last


def get_default_version() -> Optional[str]:
    """The manager's default Blender version (``X.Y.Z``), or None when it has none or cannot be asked."""
    try:
        response = get_session().request('get', _url('manager-defaults/'), headers=get_auth_headers(),
                                         timeout=TIMEOUT_SECONDS)
        if handle_auth_response(response) or response.status_code != 200:
            return None
        version = response.json().get('default_blender_version')
    except (requests.exceptions.RequestException, ValueError, AttributeError):
        return None
    return version if isinstance(version, str) and version else None
