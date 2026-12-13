# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker page control actions: Pause, Resume and Rename (worker management WM-PA-1, WM-PA-6).

POST /api/control/pause   -- save ``paused: true``, then pause; 503 when it cannot be saved
POST /api/control/resume  -- save ``paused: false``, then resume; 503 when it cannot be saved
POST /api/control/rename  -- ``{"name": "<new name>"}``: a name request (WM-NM-5)

``wsgi_app`` has already checked the page password, the shutdown guard and the
body cap. Rename answers 400 for a body that is not a JSON object with a text
``name`` (before the rule is looked at), 400 with the WM-NM-3 message for a name
that breaks the rule, 503 when the request cannot be saved, else 200 with the
cleaned name and the request's seq; the manager's answer shows later in the
status.
"""
import json
import logging
from typing import Callable, Iterable

from sethlans_worker_agent import config_store, job_processor
from sethlans_worker_agent.identity import name_request
from sethlans_worker_agent.web_ui.http_helpers_wsgi import send_json_wsgi
from sethlans_worker_agent.worker_pause import PauseSaveError

logger = logging.getLogger(__name__)

NOT_PAUSED_TEXT = "The pause could not be saved; see the worker log."
NOT_RESUMED_TEXT = "The resume could not be saved; see the worker log."
BAD_BODY_TEXT = "The request must be a JSON object with a text name."
NOT_RENAMED_TEXT = "The name request could not be saved; see the worker log."
_STORE_ERRORS = (config_store.ConfigReadError, config_store.ConfigLockTimeoutError, OSError)


def handle_pause(start_response: Callable) -> Iterable[bytes]:
    """WM-PA-1: pause, saved first."""
    try:
        job_processor.pause()
    except PauseSaveError:
        return send_json_wsgi(start_response, {'error': NOT_PAUSED_TEXT}, 503)
    return send_json_wsgi(start_response, {'status': 'paused'})


def handle_resume(start_response: Callable) -> Iterable[bytes]:
    """WM-PA-1: resume, saved first."""
    try:
        job_processor.resume()
    except PauseSaveError:
        return send_json_wsgi(start_response, {'error': NOT_RESUMED_TEXT}, 503)
    return send_json_wsgi(start_response, {'status': 'resumed'})


def _name_of(body: bytes):
    """The ``name`` text of the body; ``ValueError`` when it is not a JSON object with a text ``name``."""
    try:
        data = json.loads(body)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise ValueError(BAD_BODY_TEXT) from None
    if not isinstance(data, dict) or not isinstance(data.get('name'), str):
        raise ValueError(BAD_BODY_TEXT)
    return data['name']


def handle_rename(start_response: Callable, body: bytes) -> Iterable[bytes]:
    """WM-PA-6: save a name request for the page's Rename."""
    try:
        cleaned = name_request.check_name(_name_of(body))
    except ValueError as invalid:  # not a JSON object with a text name, or a name that breaks the rule (its message)
        return send_json_wsgi(start_response, {'error': str(invalid)}, 400)
    try:
        request = name_request.create_request(cleaned)
    except name_request.NameRequestError as failed:  # the counter is used up or keeps changing
        return send_json_wsgi(start_response, {'error': str(failed)}, 503)
    except _STORE_ERRORS:
        logger.error("The name request could not be saved.", exc_info=True)
        return send_json_wsgi(start_response, {'error': NOT_RENAMED_TEXT}, 503)
    return send_json_wsgi(start_response, {'status': 'ok', 'name': request['name'], 'seq': request['seq']})
