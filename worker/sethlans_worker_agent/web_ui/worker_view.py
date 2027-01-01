# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker page's view of the worker's name, hold and manager state (worker management WM-PA-2, WM-PA-4, WM-PA-6).

``fields()`` returns the keys ``GET /api/status`` adds under ``worker``: the
name the manager answered, the pending name request ("renaming to"), the
manager's last answer to a request, the manager state with its sentence and, only while the worker waits for approval,
the verify code the admin compares (WM-ID-5). The verify code is a one-way HMAC
of the token, useless without the manager's Accept click, and is shown only in
that one state. ``open_fields()`` is the part shown without the page password:
the manager state alone.

The hold is not shown (the manager gets it on the heartbeat).

One lenient read of ``config.json`` per request, passed to every reader: an unreadable file shows no name and no
request, it never fails the status.
"""
from shared.worker_identity import request_from
from sethlans_worker_agent import config_store, manager_state
from sethlans_worker_agent.identity import heartbeat as identity_heartbeat
from sethlans_worker_agent.identity import verify_code


def _saved() -> dict:
    try:
        return config_store.load()
    except (OSError, ValueError):
        return {}


def open_fields() -> dict:
    """The keys anybody may read."""
    state = manager_state.current()
    return {'manager_state': state, 'manager_state_text': manager_state.TEXTS.get(state)}


def fields() -> dict:
    """The new ``worker`` keys of the status snapshot."""
    saved = _saved()
    name = saved.get('worker_name')
    request = request_from(saved)
    state = manager_state.current()
    return {
        'worker_name': name if isinstance(name, str) and name else None,
        'renaming_to': request['name'] if request else None,
        'name_result': identity_heartbeat.last_result(),
        'manager_state': state,
        'manager_state_text': manager_state.TEXTS.get(state),
        'verify_code': verify_code.code_from(saved) if state == manager_state.PENDING else None,
    }
