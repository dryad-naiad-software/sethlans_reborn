# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Drop the saved token after a heartbeat 401 (worker management WM-PA-5).

A 401 on the (certificate-pinned) heartbeat means the manager no longer knows
this token. The worker drops it, keeping its machine id, worker uuid and
name request, so its next enrollment sends no token proof (WM-ID-3). The drop
is a compare-and-set on the token that failed: a newer token (a re-enrollment
that finished meanwhile) is kept. The file is read strictly under the lock,
so one that cannot be read is never written. The in-memory ``config.API_TOKEN``
is cleared only while it still is the failed token (a newer saved token replaces it).
Only a heartbeat 401 calls this; the heartbeat's 403 and the job endpoints' answers
never do. Neither token is logged.
"""
import logging

from sethlans_worker_agent import config, config_store

logger = logging.getLogger(__name__)

TOKEN_KEY = "manager.api_token"


def _forget(failed_token, newer=None) -> None:
    """Clear the in-memory token when it is still the failed one; a newer saved token (non-empty text) replaces it."""
    if config.API_TOKEN == failed_token:
        config.API_TOKEN = newer if isinstance(newer, str) and newer and newer != failed_token else ""


def drop_failed_token(failed_token) -> bool:
    """Drop ``failed_token`` from ``config.json`` and memory; ``True`` when it was removed from the file."""
    if not failed_token:
        return False
    try:
        config_store.set_many([(TOKEN_KEY, None)], expect={TOKEN_KEY: lambda value: value == failed_token})
    except config_store.ConfigChangedError as changed:
        logger.warning("Worker: the manager refused the saved token, but a newer one is saved; it is kept.")
        _forget(failed_token, changed.value)
        return False
    except (config_store.ConfigReadError, config_store.ConfigLockTimeoutError, OSError) as error:
        logger.error("Worker: the refused token could not be dropped from the settings file: %s", error)
        _forget(failed_token)
        return False
    _forget(failed_token)
    logger.error("Worker: the manager refused this worker's token; it was dropped. Enroll again to get a new one.")
    return True
