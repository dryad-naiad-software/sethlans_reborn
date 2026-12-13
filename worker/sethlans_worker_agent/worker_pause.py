# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's saved Pause (worker management WM-PA-1).

``paused`` is a top-level key of ``config.json``. Pause and Resume save the
file first and set (or clear) the in-memory event only after the save worked,
both under one lock, so the event never says paused while the file says
otherwise and two clicks cannot interleave. A failed save raises
:class:`PauseSaveError` and leaves the event as it was.

``restore()`` reads the saved value into the event. The worker calls it
before the worker page starts and before the first poll. A settings file that
cannot be read counts as paused (logged): the owner paused the machine on
purpose and an unreadable file must not undo that. The saved key is read
strictly (``load_strict``), never from a legacy ``config.ini``.

Lock order: ``_lock`` is held across the ``config_store`` write (its own locks
are leaves below it) and nothing else is taken inside it. The event's own lock
is a leaf.
"""
import logging
import threading

from sethlans_worker_agent import config_store, poll_wake

logger = logging.getLogger(__name__)

PAUSED_KEY = "paused"
_STORE_ERRORS = (config_store.ConfigReadError, config_store.ConfigLockTimeoutError, OSError)

_lock = threading.Lock()
_event = threading.Event()


class PauseSaveError(OSError):
    """The pause or resume could not be saved to ``config.json``; nothing changed."""


def is_paused() -> bool:
    """Whether the worker is paused (lock-free read of the event)."""
    return _event.is_set()


def _change(paused: bool) -> None:
    with _lock:
        was_paused = _event.is_set()
        try:
            config_store.set(PAUSED_KEY, paused)
        except _STORE_ERRORS as error:
            logger.error("Worker: the %s could not be saved: %s", "pause" if paused else "resume", error)
            raise PauseSaveError(str(error)) from error
        if paused:
            _event.set()
        else:
            _event.clear()
    if paused:
        logger.info("Worker paused. Job polling suspended.")
    else:
        logger.info("Worker resumed. Job polling active.")
        if was_paused:
            poll_wake.wake()  # outside _lock: the loop polls at once (RP-8)


def pause() -> None:
    """Save ``paused: true``, then set the event. In-flight jobs continue; heartbeats continue."""
    _change(True)


def resume() -> None:
    """Save ``paused: false``, then clear the event."""
    _change(False)


def restore() -> bool:
    """Set the event from the saved value; returns whether the worker starts paused."""
    with _lock:
        try:
            saved = config_store.load_strict().get(PAUSED_KEY) is True
        except _STORE_ERRORS as error:
            logger.error("Worker: the saved pause could not be read (%s); starting paused.", error)
            saved = True
        if saved:
            _event.set()
        else:
            _event.clear()
    if saved:
        logger.info("Worker starts paused (saved pause).")
    return saved
