# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Worker page: when this machine may render (issue #886).

GET  /api/when/         -- page password or this same computer (``web_ui.access``): the settings,
                           where each comes from, and one sentence
POST /api/control/when  -- save one or more of them, all or none; the answer is the new GET answer

A save names only what somebody changed, so two saves of different settings
both stay. 400 for a body that is not exactly right, 409 when an environment
variable sets a value it would change (nothing is saved), 503 when the config
file cannot be read or written. ``wsgi_app`` has already checked the page
password, the shutdown guard and the body cap.
"""
import logging
from typing import Callable, Iterable

from sethlans_worker_agent import config_store, render_rules
from sethlans_worker_agent.web_ui import when_view
from sethlans_worker_agent.web_ui.http_helpers_wsgi import send_json_wsgi

logger = logging.getLogger(__name__)

NOT_SAVED_TEXT = "The settings could not be saved; see the worker log."


def handle_when_get(start_response: Callable) -> Iterable[bytes]:
    """GET /api/when/"""
    return send_json_wsgi(start_response, when_view.view(render_rules.current()))


def handle_when_save(start_response: Callable, body: bytes) -> Iterable[bytes]:
    """POST /api/control/when; ``body`` is already within the size cap."""
    try:
        rules = render_rules.save(when_view.parse_body(body))
    except ValueError as invalid:
        return send_json_wsgi(start_response, {'error': str(invalid)}, 400)
    except render_rules.FixedByEnvironment as fixed:
        names = ' and '.join(name.replace('_', ' ') for name in fixed.names)
        text = f"Nothing was saved: {names} can only be changed in the environment variables of this worker."
        return send_json_wsgi(start_response, {'error': text}, 409)
    except (config_store.ConfigLockTimeoutError, OSError):  # ConfigReadError is an OSError
        logger.error("The settings for when to render could not be saved.", exc_info=True)
        return send_json_wsgi(start_response, {'error': NOT_SAVED_TEXT}, 503)
    return send_json_wsgi(start_response, when_view.view(rules))
