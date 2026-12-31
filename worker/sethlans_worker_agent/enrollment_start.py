# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Enrollment when the agent starts (setup-rebuild FR-WK-6, FR-WK-7, FR-DK-5).

``take_key()`` runs in ``agent.main`` right after the page password is read
from the environment, before any thread or child process starts: it removes
``SETHLANS_WORKER_ENROLLMENT_KEY`` from ``os.environ`` and keeps it in this
module (empty or blank counts as unset), so Caddy, Blender and Unreal never
inherit it. Nothing reads the variable after that.

``wait_until_enrolled(shutdown_event, front_end_failed)`` runs on the main
thread after the worker page is up and before the main loop:

- A saved API token: ``config`` is reloaded so the saved values are live;
  the worker is enrolled once ``config.API_TOKEN`` holds the token. When the
  reload did not pick it up (the file was being replaced), it looks again
  after 60 s (interruptible).
- No token and a key taken by ``take_key`` (Docker worker images):
  enroll as before, with the manager from ``SETHLANS_MANAGER_HOST`` and
  ``SETHLANS_MANAGER_PORT`` or else from the manager broadcasts (one manager,
  or the one named by ``SETHLANS_MANAGER_ID``), five tries (0, 1, 3, 9, 27 s
  apart), through the same ``setup_cli.enroll.enroll_pairs`` as
  ``--setup-apply``. A try fails on an enrollment error and also when the
  answer cannot be saved (``config_store`` lock timeout or ``OSError``,
  logged). All tries failing returns ``ENROLL_FAILED`` (exit 4, as before).
  The key is dropped from memory once used.
- ``SETHLANS_WORKER_NAME`` (WM-NM-5) is the requested name of a first
  enrollment only: it is used when the worker has no ``worker_name`` and no
  name request yet, so it never undoes a later rename. A value that breaks
  WM-NM-3's rule stops the worker (``ENROLL_FAILED``) with a clear error.
- A 409 "already enrolled" answer is logged clearly, saves nothing and is not
  retried: the admin has to make it join again or remove it first.
- No token and no key: log "not enrolled; run setup" and look again every
  60 s; the worker keeps running (its page stays reachable) instead of exiting.
- When the page's HTTPS front end has failed for good (``front_end_failed``),
  a 60 s wait ends within a moment with ``FRONT_END_FAILED``: the page cannot
  be reached, so the worker ends with a reason instead of waiting on without
  one (#698). The tries with a key do not look at it: they need no page and
  end by themselves, and stopping between an answer and its save would lose
  the issued token. The main loop looks right after.

Enrollment sends its request through its own unpinned session; the first
``tls_adapter.get_session()`` after it pins to the saved fingerprint (#306).
The key and the token are never logged.
"""
import importlib
import logging
import math
import os
import socket
from typing import Callable, MutableMapping, Optional, Tuple

from shared import polled_wait
from shared.hostnames import clean_hostname
from shared.worker_identity import request_from
from sethlans_worker_agent import api_auth, config, config_store, enrollment_client, manager_state
from sethlans_worker_agent.identity import name_request
from sethlans_worker_agent.multicast_listener import MulticastListener
from sethlans_worker_agent.setup_cli import enroll

logger = logging.getLogger(__name__)

ENV_KEY = 'SETHLANS_WORKER_ENROLLMENT_KEY'
ENV_NAME = 'SETHLANS_WORKER_NAME'
NOT_ENROLLED_TEXT = "not enrolled; run setup"
RETRY_SECONDS = 60
BACKOFF_SECONDS = (0, 1, 3, 9, 27)

ENROLLED = 0
ENROLL_FAILED = 4  # worker exit codes: 5 is ui_password_env.UI_PASSWORD_FAILED
SHUTDOWN = -1
FRONT_END_FAILED = -2  # no exit code: agent.main ends the worker as its main loop does

_key: Optional[str] = None  # taken from the environment by take_key; used on the main thread only


def take_key(environ: MutableMapping[str, str] = os.environ) -> bool:
    """Remove ``SETHLANS_WORKER_ENROLLMENT_KEY`` from ``environ`` and keep it; ``True`` when one was set."""
    global _key
    value = environ.pop(ENV_KEY, None)
    _key = value if value and value.strip() else None
    return _key is not None


def _token_saved() -> bool:
    """Whether ``config.json`` holds a token (never a legacy ``config.ini`` one, WM-PA-5)."""
    return bool(config_store.get('manager.api_token'))


def _reload_config() -> None:
    """Re-read ``config`` so the saved token, fingerprint and manager address are live in this process."""
    importlib.reload(config)


def _saved_token_live() -> bool:
    """Reload ``config``; ``True`` when ``config.API_TOKEN`` now holds the saved token."""
    _reload_config()
    if config.API_TOKEN:
        api_auth.clear_auth_failed()  # WM-PA-5: the token now in use is the saved one
    return bool(config.API_TOKEN)


def _port(text: Optional[str]) -> int:
    try:
        port = int(text)
    except (TypeError, ValueError):
        return enroll.DEFAULT_PORT
    return port if 1 <= port <= 65535 else enroll.DEFAULT_PORT


def _manager_from_env_or_broadcast() -> Optional[Tuple[str, int]]:
    """``(host, port)`` of the manager to enroll with, or ``None`` (logged)."""
    env_host = os.environ.get('SETHLANS_MANAGER_HOST')
    env_port = os.environ.get('SETHLANS_MANAGER_PORT')
    if env_host and env_port:
        return env_host, _port(env_port)
    announcements = MulticastListener().discover()
    if not announcements:
        logger.error("Unattended enrollment: no SETHLANS_MANAGER_HOST and SETHLANS_MANAGER_PORT, and no "
                     "manager broadcast was received.")
        return None
    wanted = os.environ.get('SETHLANS_MANAGER_ID')
    if wanted and wanted in announcements:
        chosen = announcements[wanted]
    elif len(announcements) == 1:
        chosen = next(iter(announcements.values()))
    else:
        logger.error("Unattended enrollment: several managers were found and SETHLANS_MANAGER_ID does not "
                     "name one of them.")
        return None
    return str(chosen.get('ip') or chosen.get('host') or '127.0.0.1'), _port(chosen.get('port'))


def _env_name() -> Optional[str]:
    """The cleaned ``SETHLANS_WORKER_NAME``, ``None`` when unset; ``ValueError`` when it breaks the rule."""
    value = os.environ.get(ENV_NAME)
    if value is None or not value.strip():
        return None
    return name_request.check_name(value)


def _request_env_name(name: str) -> None:
    """WM-NM-5: first enrollment only (no stored name and no request yet), save a request for ``name``."""
    stored = config_store.load_strict()
    if stored.get('worker_name') or request_from(stored):
        return
    name_request.create_request(name)


def _env_name_ok() -> bool:
    """``False`` (logged) when ``SETHLANS_WORKER_NAME`` is set and breaks WM-NM-3's rule."""
    try:
        _env_name()
    except name_request.NameRequestError as error:
        logger.error("%s is not a usable worker name: %s", ENV_NAME, error)
        return False
    return True


def _shutdown_while_waiting(shutdown_event, attempt: int, delay: int) -> bool:
    """Wait ``delay`` seconds before a retry; ``True`` when shutdown came meanwhile."""
    if not delay:
        return False
    logger.info("Retrying unattended enrollment in %ds (attempt %d/%d).", delay, attempt, len(BACKOFF_SECONDS))
    return bool(shutdown_event.wait(delay))


def _request_name_from_env() -> bool:
    """WM-NM-5: save the request for ``SETHLANS_WORKER_NAME`` when it applies; ``False`` (logged) when it fails."""
    try:
        wanted = _env_name()
        if wanted is not None:
            _request_env_name(wanted)
    except (name_request.NameRequestError, config_store.ConfigLockTimeoutError, OSError) as error:
        logger.error("Unattended enrollment: %s could not be used: %s", ENV_NAME, error)
        return False
    return True


def _log_gave_up(was_issued: bool) -> None:
    if was_issued:
        logger.error("Unattended enrollment: the manager issued a token but it could not be saved after %d tries. "
                     "Enrolling again would be refused (409) for an accepted worker: the admin must use "
                     "'Make it join again' or 'Remove' in the '...' menu of the machine on the Machines page; a worker "
                     "still waiting for approval gets a fresh token by enrolling again.", len(BACKOFF_SECONDS))
    else:
        logger.error("Unattended enrollment failed after %d attempts.", len(BACKOFF_SECONDS))


def _save_answer(result: dict, pairs: list, attempt: int) -> bool:
    """Save an enrollment answer; ``False`` when this try failed (logged), ``True`` when saved or a newer token won."""
    guard = enroll.token_expect(result)
    try:
        config_store.set_many(pairs, expect=guard) if guard else config_store.set_many(pairs)
    except config_store.ConfigChangedError:
        logger.warning("Unattended enrollment: a newer token was saved meanwhile; it is kept.")
    except (config_store.ConfigLockTimeoutError, OSError) as error:
        logger.warning("Unattended enrollment attempt %d: the answer could not be saved: %s", attempt, error)
        return False
    return True


def _enroll_from_env(key: str, shutdown_event) -> int:
    manager = _manager_from_env_or_broadcast()
    if manager is None:
        return ENROLL_FAILED
    host, port = manager
    hostname = clean_hostname(socket.gethostname())
    if not _request_name_from_env():
        return ENROLL_FAILED
    issued = None  # (answer, pairs) once the manager answered: only the save is tried again, never the enrollment
    for attempt, delay in enumerate(BACKOFF_SECONDS, start=1):
        if _shutdown_while_waiting(shutdown_event, attempt, delay):
            return SHUTDOWN
        if issued is None:
            try:
                issued = enroll.enroll_pairs(host, port, key, hostname)
            except enrollment_client.AlreadyEnrolledError as error:
                manager_state.set_state(manager_state.ALREADY_ENROLLED)  # WM-PA-4
                logger.error("Unattended enrollment: %s Nothing was saved; giving up.", error)
                return ENROLL_FAILED
            except enrollment_client.EnrollmentError as error:
                logger.warning("Unattended enrollment attempt %d failed (%s): %s", attempt,
                               enroll.error_code(error), error)
                continue
        if _save_answer(*issued, attempt):
            logger.info("Unattended enrollment with manager %s at %s:%d succeeded.", issued[0]['manager_id'],
                        host, port)
            return ENROLLED
    _log_gave_up(issued is not None)
    return ENROLL_FAILED


def _wait_for_next_look(shutdown_event, front_end_failed: Optional[Callable[[], bool]]) -> None:
    """Wait ``RETRY_SECONDS``; a shutdown ends it at once, a failed front end at the next poll (#698)."""
    def not_after(deadline: float) -> float:
        return -math.inf if front_end_failed() else deadline
    polled_wait.wait_polled(shutdown_event.wait, RETRY_SECONDS, not_after if front_end_failed else None)


def wait_until_enrolled(shutdown_event, front_end_failed: Optional[Callable[[], bool]] = None) -> int:
    """``ENROLLED``, ``ENROLL_FAILED`` (key given, every try failed), ``SHUTDOWN`` or ``FRONT_END_FAILED``.

    ``front_end_failed`` says whether the page's front end has failed for good; ``None`` when there is no page.
    """
    global _key
    if not _env_name_ok():
        return ENROLL_FAILED
    while not shutdown_event.is_set():
        if _token_saved():
            _key = None  # enrolled already: the key is not needed, so it is not kept in memory
            if _saved_token_live():
                if manager_state.current() == manager_state.NOT_ENROLLED:
                    manager_state.set_state(manager_state.UNKNOWN)  # until the first heartbeat answer
                return ENROLLED
            logger.warning("Worker: a manager token is saved but could not be loaded. Checking again in %d s.",
                           RETRY_SECONDS)
        elif _key:
            key, _key = _key, None
            code = _enroll_from_env(key, shutdown_event)
            if code != ENROLLED:
                return code
            continue  # the saved token is loaded at the top of the loop
        else:
            manager_state.set_state(manager_state.NOT_ENROLLED)  # WM-PA-4
            logger.warning("Worker %s: no manager token is saved and %s is not set. Checking again in %d s.",
                           NOT_ENROLLED_TEXT, ENV_KEY, RETRY_SECONDS)
        _wait_for_next_look(shutdown_event, front_end_failed)
        # A shutdown goes first: Caddy may end because the worker is being stopped.
        if front_end_failed and front_end_failed() and not shutdown_event.is_set():
            return FRONT_END_FAILED
    return SHUTDOWN
