# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The one manager call that hands over the end of this machine's log (#895): ``POST heartbeat/log/``.

``post_log(body, stop)`` tries like ``api_benchmark.post_report`` (a 5xx or a network error is tried again,
the waits end with the shutdown event) and never raises. It logs nothing itself, because every line it wrote
would be part of the next log that is sent: ``log_request`` writes the one line about the outcome.

The body of the answer is not read.
A redirect is not followed: it would send the log to another address, whose certificate is not checked.
"""
import threading
from dataclasses import dataclass

import requests

from sethlans_worker_agent import config
from sethlans_worker_agent.api_auth import get_auth_headers
from sethlans_worker_agent.tls_adapter import pinned_session

ATTEMPTS = 3
BACKOFF_SECONDS = (2.0, 8.0)
TIMEOUT_SECONDS = 15

SENT = 'sent'        # 204: the manager has it
REFUSED = 'refused'  # any other answer below 500: trying again would change nothing
UNSENT = 'unsent'    # no usable answer after the last try


@dataclass(frozen=True)
class LogOutcome:
    outcome: str
    detail: str = ''  # the status or the kind of error; never an address or the manager's text


def _attempt(session, body: dict) -> LogOutcome:
    try:
        response = session.request('post', f"{config.MANAGER_API_URL}heartbeat/log/", json=body,
                                   headers=get_auth_headers(), timeout=TIMEOUT_SECONDS, allow_redirects=False,
                                   stream=True)
        response.close()
    except requests.exceptions.RequestException as exc:
        return LogOutcome(UNSENT, type(exc).__name__)
    if response.status_code == 204:
        return LogOutcome(SENT)
    # A refused token is not handled here: the next heartbeat meets it and says so.
    return LogOutcome(UNSENT if response.status_code >= 500 else REFUSED, f"HTTP {response.status_code}")


def post_log(body: dict, stop: threading.Event) -> LogOutcome:
    """Send one answer to a log request; ``stop`` (the shutdown event) ends the tries."""
    last = LogOutcome(UNSENT)
    try:
        with pinned_session() as session:  # this thread ends after the call, so the session is closed with it
            for attempt in range(ATTEMPTS):
                last = _attempt(session, body)
                if last.outcome != UNSENT or attempt + 1 == ATTEMPTS or stop.wait(BACKOFF_SECONDS[attempt]):
                    break
    except requests.exceptions.RequestException as exc:  # the manager's certificate is not known: nothing is sent
        return LogOutcome(UNSENT, type(exc).__name__)
    return last
