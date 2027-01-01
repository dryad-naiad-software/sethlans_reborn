# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Waitress launch orchestration for the Sethlans Manager (Phase 5).

Phase 5 of the Waitress migration wired
the manager's serving path to Waitress+WSGI with two loopback
listeners:

* ``127.0.0.1:<public_port>``   — public-origin, fronted by Caddy's
  public TLS vhost.
* ``127.0.0.1:<internal_port>`` — internal-origin, fronted by Caddy's
  loopback plaintext vhost (tray helper route).

The two listeners share the same Django WSGI application; the
``UrlconfOriginMiddleware`` (installed very early in ``MIDDLEWARE``)
pins ``request.urlconf`` to ``urls_loopback`` when the incoming
``SERVER_PORT`` matches the internal listener.

Threading model:

* Each listener runs in a dedicated daemon thread.
* The main thread blocks on a ``threading.Event`` that is set by
  ``SIGINT`` / ``SIGTERM`` handlers, by a listener-thread crash, or by
  an explicit call to :func:`stop_waitress_listeners` (tests).
* On shutdown both servers stop in order (``waitress_connections``) and
  each thread is joined, all within one time limit.

Waitress itself is started with ``install_signal_handlers=False``
(launcher owns signals) and ``trusted_proxy`` left unset (explicit —
no ``X-Forwarded-*`` header trust; this pins the port-detection the
urlconf-origin middleware relies on).
"""

from __future__ import annotations

import logging
import signal
import sys
import threading
import time
from pathlib import Path

import waitress

from sethlans_manager import waitress_connections
from sethlans_manager.waitress_body_limits import limit_request_bodies
from sethlans_manager.waitress_config import get_waitress_tuning
from shared.start_failure import report

logger = logging.getLogger(__name__)

# Module-level state so signal handlers (and tests) can drive the
# listeners from outside ``launch()``.
_servers: list = []
_threads: list = []
_shutdown_event = threading.Event()
# How long shutdown waits for the Blender cache runner thread to end.
BLENDER_CACHE_JOIN_SECONDS = 5.0
# How long shutdown waits for the worker watch thread to end (WM-AL-2).
WORKER_WATCH_JOIN_SECONDS = 5.0


def _listener_thread_main(server, label: str) -> None:
    """Entry point for a Waitress listener thread.

    Logs unhandled exceptions and sets the module-level shutdown event
    so the main thread unblocks if one of the listeners crashes.
    """
    try:
        server.run()
    except Exception as exc:  # pragma: no cover - defensive
        report(f"Waitress {label} listener crashed: {exc}")
        _shutdown_event.set()


def _install_signal_handlers() -> None:
    """Install ``SIGTERM`` / ``SIGINT`` handlers that trigger shutdown.

    Waitress is spawned with ``install_signal_handlers=False`` so this
    process (or the launcher that supervises it) owns signal handling.
    On POSIX, ``SIGTERM`` and ``SIGINT`` both trigger graceful shutdown.
    On Windows, ``SIGINT`` is reliably deliverable; ``SIGTERM`` is best
    effort (the launcher's Job-Object contract handles the actual
    termination when the user-mode handler cannot run).
    """
    def _handler(signum, _frame):  # pragma: no cover - exercised via kill
        print(
            f"\n[INFO] Received signal {signum}; stopping Waitress "
            f"listeners...",
            file=sys.stderr,
        )
        _shutdown_event.set()

    signal.signal(signal.SIGINT, _handler)
    if hasattr(signal, "SIGTERM"):
        try:
            signal.signal(signal.SIGTERM, _handler)
        except (ValueError, OSError):  # pragma: no cover - non-main thread
            pass


def launcher_gone() -> None:
    """``shared.launcher_watch``'s stop request: the same event a stop signal sets (#610)."""
    logger.warning("The launcher is gone; stopping the manager.")
    _shutdown_event.set()


def stop_asked() -> None:
    """An admin shut Sethlans down in the web app (#887): the same event a stop signal sets."""
    logger.info("Shut down in the web app; stopping the manager.")
    _shutdown_event.set()


def stop_waitress_listeners(join_timeout: float = 10.0) -> None:
    """Stop both Waitress listeners in order (``waitress_connections``) and join their threads.

    ``join_timeout`` is for all of it together. Safe to call multiple times:
    subsequent calls are no-ops against the already-drained module-level lists.
    """
    try:
        busy = waitress_connections.stop(_servers, _threads, time.monotonic() + join_timeout)
    except Exception as exc:  # pragma: no cover - defensive
        print(f"[WARNING] Error closing the Waitress servers: {exc}", file=sys.stderr)
        busy = []
    for th in busy:
        print(
            f"[WARNING] Waitress thread {th.name!r} did not exit "
            f"within {join_timeout}s; continuing shutdown.",
            file=sys.stderr,
        )
    _servers.clear()
    _threads.clear()


def launch(
    public_port: int,
    internal_port: int,
    ini_path: Path,
) -> None:
    """Start two Waitress listeners and block on the shutdown event.

    :param public_port: Public-origin plaintext port (Caddy public vhost
        proxies here).
    :param internal_port: Internal-origin plaintext port (Caddy loopback
        vhost proxies here).
    :param ini_path: Path to ``sethlans.ini`` — used to resolve tuning
        overrides (see :mod:`sethlans_manager.waitress_config`).
    """
    from sethlans_manager.wsgi import application as wsgi_app

    tuning = get_waitress_tuning(ini_path)

    # Let Caddy's ``X-Forwarded-Proto`` header reach Django so
    # ``SECURE_PROXY_SSL_HEADER`` can resolve the original scheme
    # to HTTPS and DRF's FileField builds correct absolute URLs
    # (media/asset downloads).
    #
    # Waitress 3.x defaults to ``clear_untrusted_proxy_headers=True``,
    # which strips every ``X-Forwarded-*`` header when no
    # ``trusted_proxy`` is configured. We can't USE ``trusted_proxy``
    # here: Waitress normalises ``SERVER_PORT`` to 443/80 based on
    # the forwarded scheme, which would shatter
    # ``UrlconfOriginMiddleware``'s port-based URLconf split.
    #
    # Disabling the untrusted-header scrub keeps Waitress's socket-
    # derived ``SERVER_PORT`` intact AND lets the forwarded proto
    # through for Django to interpret. Safety: Waitress binds
    # ``127.0.0.1`` only, so no external client reaches the listener
    # directly, but a program on this host can, and it can send any
    # ``X-Forwarded-*`` header. So the forwarded CLIENT ADDRESS is
    # trusted only on a request that carries the per-start secret Caddy
    # sets (``workers.views._helpers.client_ip``, issue #420). Caddy's
    # ``reverse_proxy`` replaces any incoming ``X-Forwarded-*`` from
    # external requests (no ``trusted_proxies``).
    proxy_kwargs = {
        "clear_untrusted_proxy_headers": False,
    }

    public_server = waitress.create_server(
        wsgi_app,
        host="127.0.0.1",
        port=public_port,
        ident="sethlans-manager-public",
        **proxy_kwargs,
        **tuning,
    )
    internal_server = waitress.create_server(
        wsgi_app,
        host="127.0.0.1",
        port=internal_port,
        ident="sethlans-manager-loopback",
        **proxy_kwargs,
        **tuning,
    )
    # Per-path body limits (issue #260): the public listener keeps the
    # tuning's limit for upload paths only; the internal listener
    # serves no upload path, so every path there gets the small limit.
    limit_request_bodies(public_server, allow_uploads=True)
    limit_request_bodies(internal_server, allow_uploads=False)
    _servers.extend([public_server, internal_server])

    public_thread = threading.Thread(
        target=_listener_thread_main,
        args=(public_server, "public"),
        name="manager-waitress-public",
        daemon=True,
    )
    internal_thread = threading.Thread(
        target=_listener_thread_main,
        args=(internal_server, "loopback"),
        name="manager-waitress-loopback",
        daemon=True,
    )
    _threads.extend([public_thread, internal_thread])

    # Issue #295: animation videos a stopped server left ASSEMBLING are
    # marked ERROR here, once, first: every build is started by a
    # request, so before the listeners nothing of this process is
    # building.  Never from apps.ready(), which management commands run.
    from workers.animation_video_startup import reset_for_server
    reset_for_server()
    # Issue #294: the parts check (FFmpeg, may download) starts in the
    # serving process only, without waiting.  It goes before the start
    # hook; builds wait PENDING while it runs and are queued again after.
    from workers.parts_check_startup import start_for_server
    start_for_server()
    # The build queue starts in the serving process only, once.
    from workers.video_startup import on_server_start
    on_server_start()
    from workers.video_ffmpeg import stop_all as stop_ffmpeg_runs
    # Issue #292: the Blender series fetch starts in the serving
    # process only, never from apps.ready() for management commands.
    from workers.release_cache_startup import start_release_cache_populate
    start_release_cache_populate()
    # The Blender build cache (re-queue, reconcile, runner thread) starts
    # in the serving process only; each step logs and swallows its error.
    from workers.services.blender_cache import runner as blender_cache_runner
    blender_cache_runner.start_for_server()
    # Issue #932: tell the admins when the farm trusts another certificate than this start's.
    from workers.services.certificate_alert import check_for_server
    check_for_server()
    # Worker management WM-AL-2: the watch (offline alerts, take-backs) runs in the
    # serving process only; it starts before the listeners so its grace begins now.
    from workers.services import worker_watch
    worker_watch.start()
    public_thread.start()
    internal_thread.start()

    print(
        f"[INFO] Public Waitress listener on "
        f"http://127.0.0.1:{public_port}/ (Caddy terminates TLS)",
    )
    print(
        f"[INFO] Loopback Waitress listener on "
        f"http://127.0.0.1:{internal_port}/api/status/public/",
    )

    _install_signal_handlers()

    try:
        # Block until a signal handler or a listener-thread crash sets
        # the event. ``wait()`` releases the GIL so the listener threads
        # can actually run.
        _shutdown_event.wait()
    finally:
        try:
            # VO-ENC-9: no ffmpeg run outlives the manager. First, because it takes no time and the
            # listeners may (#887). No request waits for ffmpeg: builds run on threads of their own.
            stop_ffmpeg_runs()
        finally:
            try:
                stop_waitress_listeners()
            finally:
                # A download in progress stops between chunks and goes back to
                # QUEUED before the process ends (BS-MGR-6).
                try:
                    blender_cache_runner.stop(join_timeout=BLENDER_CACHE_JOIN_SECONDS)
                finally:
                    worker_watch.stop(join_timeout=WORKER_WATCH_JOIN_SECONDS)
