# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Entrypoint for the manager Docker image (issue #296).

On a native install the launcher runs the manager as a child process and
then starts Caddy (TLS on the public port). The manager image has no
launcher main loop, so this module does the same job in the container:

0. Check the data folder (``SETHLANS_MANAGER_DATA_DIR``, ``/data`` in
   the image): missing or relative -> exit 2; not writable -> exit 3 with
   a one-paragraph chown fix; then restrict it to mode 0700 (see
   :mod:`launcher.container_checks`).
1. Resolve the TLS cert and key exactly as the manager does (BYO via
   ``SETHLANS_TLS_CERT_FILE`` / ``SETHLANS_TLS_KEY_FILE``, else a
   self-signed pair in ``<data folder>/tls``), so Caddy has them
   before it starts.
2. Make the per-start proxy secret (``shared.proxy_trust``; Caddy and the
   manager inherit it) and run ``manager/run_manager.py`` (Waitress on
   loopback) as a child. Any command-line arguments (for example
   ``--dev``) are passed on.
3. Once the manager's own process listens on its public app port
   (``launcher.waitress_ready``, no time limit; ends when the manager exits
   or a stop arrives), start Caddy through the shared
   :class:`CaddySupervisor`, built by
   :func:`launcher.caddy_launcher.build_manager_caddy_supervisor`,
   with the static Caddyfile named by ``SETHLANS_MANAGER_CADDYFILE_PATH``.
   Caddy never starts before the manager listens (issue #420).

Then it waits, and once the manager has published its
``broadcaster_params.json`` it starts the discovery announcements (see
:mod:`launcher.container_broadcaster`, issue #416):

* SIGTERM / SIGINT (``docker stop``): stop the announcements, the
  manager and Caddy, exit 0.
* The manager exits on its own: stop the announcements and Caddy, exit
  with the manager's code.
* Caddy gives up after its restart budget: stop the announcements and
  the manager, exit 1.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
MANAGER_DIR = PROJECT_ROOT / "manager"


class StopFlag:
    """Set by the signal handler, read by the main loop.

    A plain attribute, not a ``threading.Event``: ``Event.set()`` takes
    a lock, and a signal landing while the main thread holds that lock
    inside ``Event.wait()`` would deadlock.
    """

    def __init__(self) -> None:
        self.requested = False


_STOP = StopFlag()


def install_signal_handlers(stop: StopFlag) -> None:
    """Set ``stop.requested`` on SIGTERM and SIGINT.

    PID 1 in a container gets no default signal action, so without a
    handler ``docker stop`` would wait out its timeout and SIGKILL.
    The handler only sets the flag; :func:`supervise` does the rest.
    """
    def _handler(_signum, _frame):
        stop.requested = True

    signal.signal(signal.SIGTERM, _handler)
    signal.signal(signal.SIGINT, _handler)


if __name__ == "__main__":
    # Before the heavier imports below, so an early docker stop is seen.
    install_signal_handlers(_STOP)

# Run as a script (``python /app/launcher/container_entrypoint.py``):
# put the project root (for ``launcher`` / ``shared``) and ``manager/``
# (for ``sethlans_manager``) on sys.path, as run_manager.py does.
for _path in (str(MANAGER_DIR), str(PROJECT_ROOT)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from launcher.broadcaster_supervisor import broadcaster_params_dir  # noqa: E402
from launcher.caddy_launcher import (  # noqa: E402
    CADDYFILE_PATH_ENV,
    build_manager_caddy_supervisor,
)
from launcher.container_broadcaster import ContainerBroadcaster  # noqa: E402
from launcher.container_checks import data_dir_problem  # noqa: E402
from launcher.setup_helpers import CADDY_LOOPBACK_PORT  # noqa: E402
from launcher import waitress_ready  # noqa: E402
from sethlans_manager.tls_setup import (  # noqa: E402
    get_config_file_path,
    setup_certificates,
)
from sethlans_manager.waitress_config import (  # noqa: E402
    get_waitress_internal_port,
    get_waitress_public_port,
)
from shared.cert_utils import CertificateError  # noqa: E402
from shared import proxy_trust, public_host  # noqa: E402
from shared.manager_shutdown import IN_CONTAINER_ENV  # noqa: E402
from shared.public_port import manager_public_port  # noqa: E402

logger = logging.getLogger("sethlans.container")

RUN_MANAGER_PY = MANAGER_DIR / "run_manager.py"
POLL_SECONDS = 0.5
# ``docker stop`` waits 10 s before SIGKILL; stay inside that.
CADDY_STOP_TIMEOUT = 3.0
MANAGER_STOP_TIMEOUT = 5.0
EXIT_CONFIG_ERROR = 2


def resolve_public_port(ini_path: Path) -> int:
    """Return Caddy's public TLS port.

    Same order the manager uses for its advertised port:
    ``SETHLANS_MANAGER_PORT`` > settings file ``[server] port`` > 8080.
    """
    return manager_public_port(ini_path)


def build_supervisor():
    """Resolve cert, key and ports; return a ready-to-start supervisor."""
    caddyfile = os.environ.get(CADDYFILE_PATH_ENV)
    if not caddyfile:
        raise ValueError(
            f"{CADDYFILE_PATH_ENV} is not set; this entrypoint is for "
            "the manager container image, which ships a static Caddyfile"
        )
    cert_path, key_path, _cert = setup_certificates(
        dev_mode=False, manager_dir=MANAGER_DIR, project_root=PROJECT_ROOT,
    )
    ini_path = get_config_file_path()
    return build_manager_caddy_supervisor(
        caddyfile_path=Path(caddyfile),
        public_tls_port=resolve_public_port(ini_path),
        loopback_plaintext_port=CADDY_LOOPBACK_PORT,
        cert_path=Path(cert_path),
        key_path=Path(key_path),
        manager_data_dir=MANAGER_DIR,
        waitress_public_port=get_waitress_public_port(ini_path),
        waitress_internal_port=get_waitress_internal_port(ini_path),
        public_bind=public_host.bind_line(public_host.bind_addresses(ini_path)),  # #706
    )


def _pause(stop: StopFlag, seconds: float) -> bool:
    """Sleep ``seconds``; ``True`` once a stop signal arrived."""
    time.sleep(seconds)
    return stop.requested


def _manager_never_listened(manager: subprocess.Popen, caddy, stop: StopFlag) -> int:
    """Stop everything; the exit code: 0 after a stop signal, else the manager's own code (12: no
    admin account) when it ended by itself, else 1."""
    ended = manager.poll()  # before stop_all: a manager that ended on its own keeps its own code
    stop_all(manager, caddy)
    if stop.requested:
        return 0
    return 1 if ended is None else exit_code_for(ended)


def spawn_manager(args: List[str]) -> subprocess.Popen:
    """Start ``run_manager.py`` with the container's stdio and env.

    The manager publishes ``broadcaster_params.json`` into the data
    folder (``/data``), where the entrypoint picks it up (#416). It is
    told that it runs in a container (#887).
    """
    cmd = [sys.executable, str(RUN_MANAGER_PY), *args]
    logger.info("Starting manager: %s", " ".join(cmd))
    return subprocess.Popen(cmd, cwd=str(MANAGER_DIR), env={**os.environ, IN_CONTAINER_ENV: "1"})


def stop_all(
    manager: Optional[subprocess.Popen], caddy,
    broadcaster: Optional[ContainerBroadcaster] = None,
) -> None:
    """Stop the manager (SIGTERM, then SIGKILL), the announcements and Caddy.

    The manager gets its SIGTERM first, so the broadcaster's short join
    overlaps the manager's shutdown instead of delaying it.
    """
    if manager is not None and manager.poll() is None:
        manager.terminate()
    if broadcaster is not None:
        broadcaster.stop()
    caddy.stop(timeout=CADDY_STOP_TIMEOUT)
    if manager is None:
        return
    try:
        manager.wait(timeout=MANAGER_STOP_TIMEOUT)
    except subprocess.TimeoutExpired:
        logger.warning(
            "Manager did not exit within %.0fs; killing it",
            MANAGER_STOP_TIMEOUT,
        )
        manager.kill()
        manager.wait()


def exit_code_for(returncode: int) -> int:
    """Map a child's return code to a shell-style exit code."""
    if returncode < 0:
        return 128 - returncode
    return returncode


def supervise(
    manager: subprocess.Popen, caddy, stop: StopFlag,
    broadcaster: Optional[ContainerBroadcaster] = None,
) -> int:
    """Wait for a stop signal, a manager exit or a Caddy failure.

    Each pass also lets *broadcaster* start once the manager's params
    are there.
    """
    while True:
        if stop.requested:
            logger.info("Stop signal received; stopping manager and Caddy")
            stop_all(manager, caddy, broadcaster)
            return 0
        returncode = manager.poll()
        if returncode is not None:
            logger.error("Manager exited (code %s); stopping Caddy", returncode)
            stop_all(None, caddy, broadcaster)
            return exit_code_for(returncode)
        if caddy.error_event.is_set():
            logger.error("Caddy failed and will not restart; stopping manager")
            stop_all(manager, caddy, broadcaster)
            return 1
        if broadcaster is not None:
            broadcaster.poll()
        time.sleep(POLL_SECONDS)


def main(
    argv: Optional[List[str]] = None, stop: Optional[StopFlag] = None,
) -> int:
    """Start Caddy and the manager, then supervise both."""
    logging.basicConfig(
        level=logging.INFO, stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )
    args = list(sys.argv[1:] if argv is None else argv)
    stop = _STOP if stop is None else stop
    install_signal_handlers(stop)
    problem = data_dir_problem()
    if problem:
        code, message = problem
        logger.error("%s", message)
        return code
    try:
        caddy = build_supervisor()
    except (CertificateError, ValueError) as exc:
        logger.error("Cannot start: %s", exc)
        return EXIT_CONFIG_ERROR
    if stop.requested:
        return 0
    proxy_trust.new_secret()  # fresh every start, never an operator's value; the manager and Caddy inherit it (#420)
    broadcaster = ContainerBroadcaster(broadcaster_params_dir())
    broadcaster.clear_stale_params()
    try:
        manager = spawn_manager(args)
    except OSError:
        logger.exception("Could not start the manager")
        return 1
    # Caddy starts only once the manager's own Waitress listens, so a program that took the
    # port first never gets what Caddy forwards (issue #420). No time limit: a slow migration
    # is waited out; the wait ends when the manager exits or a stop arrives.
    if not waitress_ready.wait_until_listening(
            get_waitress_public_port(get_config_file_path()), manager, None, lambda seconds: _pause(stop, seconds)):
        return _manager_never_listened(manager, caddy, stop)
    try:
        caddy.start()
    except Exception:
        logger.exception("Could not start Caddy; stopping the manager")
        stop_all(manager, caddy)
        return 1
    return supervise(manager, caddy, stop, broadcaster)


if __name__ == "__main__":
    sys.exit(main())
