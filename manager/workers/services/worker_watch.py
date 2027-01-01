# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker watch: one daemon thread in the serving process (worker management WM-AL-2).

``waitress_launcher.launch()`` calls :func:`start` once and :func:`stop` in its
``finally``; management commands and tests never start it (the switch
``SETHLANS_WORKER_WATCH`` is on by default, off under pytest unless a test
sets it to ``1``).  Every 30 s :func:`run_once`:

1. marks each eligible worker whose ``last_seen`` is older than the staleness
   offline, in one short transaction with its "has gone offline" alert, then
   takes its RENDERING jobs back (counted) after that commit, one Job-first
   transaction per job; a Job row is never locked while a Worker row is held;
2. runs the disabled-worker safety net, the stale-pending clean-up and the
   alert and render history prunes (:mod:`worker_watch_cleanup`), and removes old copies of machine logs;
3. raises or clears the alert for a nearly full disk (:mod:`disk_alert`, #932).

Staleness is measured from ``max(last_seen, watch_started_at)``, so a manager
restart marks nobody offline and requeues nothing.  Exceptions are caught per
worker and per tick; the thread never dies from one.
"""

import logging
import os
import sys
import threading
from datetime import timedelta

from django.db import close_old_connections, connections, transaction
from django.utils import timezone

from ..constants import WORKER_STALENESS_SECONDS
from ..constants_worker import NotificationKind
from ..models import Worker
from ..views.stuck_jobs import reap_stale_jobs
from ..worker_states import eligible_q
from . import disk_alert, worker_logs, worker_watch_cleanup, worker_watch_state
from .worker_alerts import raise_worker_alert

logger = logging.getLogger(__name__)

THREAD_NAME = 'worker-watch'
SWITCH_ENV = 'SETHLANS_WORKER_WATCH'
TICK_SECONDS = 30
_OFF_VALUES = frozenset({'0', 'false', 'off', 'no'})

_lock = threading.Lock()
_state = {'thread': None, 'stop': None}


def watch_enabled():
    """Return whether the watch may start: the switch, else on except under pytest."""
    value = os.environ.get(SWITCH_ENV)
    if value is not None:
        return value.strip().lower() not in _OFF_VALUES
    return 'pytest' not in sys.modules


def _mark_offline(pk, now, threshold):
    """Set ``offline_since`` and raise the alert in one transaction; return whether this call changed the row."""
    with transaction.atomic():
        changed = Worker.objects.filter(
            eligible_q(), pk=pk, offline_since__isnull=True, last_seen__lt=threshold,
        ).update(offline_since=now)
        if not changed:
            return False
        row = Worker.objects.filter(pk=pk).values('name', 'uuid').first()
        if row is not None:
            raise_worker_alert(NotificationKind.WORKER_OFFLINE, pk, row['name'], row['uuid'])
    return True


def _check_offline(now, stop=None):
    """Mark stale eligible workers offline, then take back every stale worker's RENDERING jobs.

    The take-back is the stuck-job reaper run directly (no debounce) on every
    tick, keyed on ``last_seen`` and re-checked under each Job lock, so a job
    whose take-back failed is retried and a worker that came back keeps its job.
    """
    threshold = now - timedelta(seconds=WORKER_STALENESS_SECONDS)
    started_at = worker_watch_state.watch_started_at()
    if started_at is not None and started_at >= threshold:
        return  # restart grace: nobody is judged before the staleness window has passed
    pks = list(Worker.objects.filter(
        eligible_q(), offline_since__isnull=True, last_seen__lt=threshold,
    ).values_list('pk', flat=True))
    for pk in pks:
        if stop is not None and stop.is_set():
            return
        try:
            _mark_offline(pk, now, threshold)
        except Exception:  # noqa: BLE001 - one worker must not stop the rest
            logger.exception("Watch: checking worker id=%s failed.", pk)
    reap_stale_jobs(threshold)


def run_once(now=None, stop=None):
    """Run one tick; each part catches its own errors (WM-AL-2).

    ``stop`` (the running thread's event) is checked between workers and jobs.
    """
    now = now or timezone.now()
    for name, step in (
        # First: a leftover job of a disabled worker goes back uncounted, not as an offline take-back.
        ("disabled-worker take-back", lambda: worker_watch_cleanup.take_back_from_disabled(stop)),
        ("offline check", lambda: _check_offline(now, stop)),
        ("stale pending clean-up", lambda: worker_watch_cleanup.remove_stale_pending(now, stop)),
        ("alert prune", worker_watch_cleanup.prune_notifications),
        ("render history prune", lambda: worker_watch_cleanup.prune_render_records(now)),
        ("log copy removal", lambda: worker_logs.remove_old_copies(now)),
        ("disk space check", disk_alert.check_disks),  # last: it may wait for a network drive
    ):
        try:
            step()
        except Exception:  # noqa: BLE001 - the watch must keep running
            logger.exception("Worker watch: %s failed.", name)


def _loop(stop):
    try:
        while not stop.is_set():
            try:
                close_old_connections()
                run_once(stop=stop)
            except Exception:  # noqa: BLE001
                logger.exception("Worker watch: tick failed.")
            stop.wait(TICK_SECONDS)
    finally:
        try:
            connections.close_all()
        except Exception:  # noqa: BLE001
            logger.exception("Worker watch: closing database connections failed.")


def start():
    """Start the watch thread once per process; return True when it started."""
    if not watch_enabled():
        logger.info("Worker watch not started: switched off.")
        return False
    with _lock:
        if _state['thread'] is not None:
            return False
        stop_event = threading.Event()  # a fresh one per start: a late stop() never reaches a newer thread
        worker_watch_state.mark_started(timezone.now())
        thread = threading.Thread(target=_loop, args=(stop_event,), name=THREAD_NAME, daemon=True)
        _state.update(thread=thread, stop=stop_event)
        thread.start()
    logger.info("Worker watch started.")
    return True


def stop(join_timeout=5.0):
    """Stop the watch and join its thread."""
    stop_event, thread = _state['stop'], _state['thread']
    if stop_event is not None:
        stop_event.set()
    if thread is not None:
        thread.join(timeout=join_timeout)


def reset_for_tests():
    """Stop the thread and forget the start time so a test can start again."""
    stop()
    with _lock:
        _state.update(thread=None, stop=None)
    worker_watch_state.clear()
