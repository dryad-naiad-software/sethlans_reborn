# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Whether an upload broke off because the manager's disk is full.

The manager refuses a large upload it has no room for from its headers alone,
and closes the connection. A worker that is still sending then mostly sees
only the broken connection, not the 507. So the question is asked again
without the file: the same headers, with the size, and ``Expect:
100-continue``. A refusal comes at once and is readable, because nothing is
on its way. A manager that has room waits for the file instead; the question
then ends with the time-out, and nothing was stored.

Not asked while the worker stops: the answer would change nothing, and the
seconds are needed to hand the job back.
"""
import logging

import requests

from sethlans_worker_agent.tls_adapter import get_session

logger = logging.getLogger(__name__)

NO_ROOM = 507
TIMEOUT_SECONDS = (3, 5)  # connect, read


def _stopping() -> bool:
    from sethlans_worker_agent.agent_shutdown import _shutdown_event  # lazy: agent_shutdown loads the web UI
    return _shutdown_event.is_set()


def refusal(exc):
    """The manager's 507 for the upload that ended with ``exc``, else ``None``. Never raises."""
    sent = getattr(exc, 'request', None)
    if not isinstance(exc, requests.exceptions.ConnectionError) or isinstance(exc, requests.exceptions.Timeout):
        return None
    headers = getattr(sent, 'headers', None) or {}
    if 'Content-Length' not in headers or not str(headers.get('Content-Type', '')).startswith('multipart/'):
        return None
    if _stopping():
        return None
    question = sent.copy()
    question.body = None
    question.headers.update({'Expect': '100-continue', 'Connection': 'close'})
    try:
        answer = get_session().send(question, timeout=TIMEOUT_SECONDS, allow_redirects=False)
    except (requests.exceptions.RequestException, OSError) as error:
        logger.debug("The manager did not say why an upload broke off (%s).", type(error).__name__)
        return None
    return answer if answer.status_code == NO_ROOM else None
