# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The manager's Caddy, as the launcher runs it (FR-LN-3, FR-SF-5).

One Caddy fronts setup mode and then the running manager, on the
manager's certificate:

* :func:`manager_tls_paths`: the pair the manager serves: its self-signed pair, in the
  folder the manager itself uses, from
  :func:`sethlans_manager.tls_setup.get_tls_dir` (the settings folder's
  ``manager/tls`` when installed; from source ``manager/tls`` or
  ``SETHLANS_MANAGER_DATA_DIR``; ``SETHLANS_TLS_DATA_DIR`` always wins;
  issue #346). The launcher makes the pair when it is missing, before
  Caddy starts. A bring-your-own certificate (``SETHLANS_TLS_CERT_FILE`` /
  ``SETHLANS_TLS_KEY_FILE``, else ``[tls] cert_file`` / ``key_file``) is
  picked by the manager's own reader, ``tls_setup.get_tls_config``, so
  Caddy serves the certificate whose fingerprint the manager reports
  (issue #347); one of the two set without the other is an error.
* :func:`start_or_retarget`: start Caddy on a public port, or restart it
  when the port or anything else in its Caddyfile changed; a no-op when
  it already runs with the same Caddyfile. The manager's site listens on
  the address ``[server] host`` names (``shared.public_host``, issue #706);
  setup's (``every_address``) on every address, so a wrong or old value
  never locks the owner out of setup.
* :func:`stop_caddy`: stop it (worker-only mode, Reset, quit).

Ports other than the public one come from the settings file
(``sethlans_manager.waitress_config``); Caddy's own loopback port is
8089 unless ``SETHLANS_MANAGER_CADDY_LOOPBACK_PORT`` names another (the
name the Docker Caddyfile uses for it). The Caddyfile is
``<manager identity folder>/caddy/Caddyfile``. The supervisor is
registered with :mod:`launcher.supervision` so the launcher's ``finally``
stops it too. Called from the launcher's loop thread only.
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path
from typing import Optional

from launcher import quit_state, supervision
from launcher.setup_helpers import CADDY_LOOPBACK_PORT
from shared import frozen_paths, proxy_trust, public_host, settings_file
from shared.public_port import manager_public_port

logger = logging.getLogger(__name__)

CADDY_LOOPBACK_PORT_ENV = "SETHLANS_MANAGER_CADDY_LOOPBACK_PORT"

# The template kwargs Caddy runs with now (None: not started by us).
_current_kwargs: Optional[dict] = None
# The public port of the last Caddy we started, kept after it stopped (issue #420: Caddy is
# down while a manager starts, and setup must come back on the port the open page uses).
_last_port: Optional[int] = None


def _ensure_manager_on_syspath() -> None:
    """Add ``manager/`` to ``sys.path`` (source mode) for ``sethlans_manager.*``."""
    manager_dir = Path(__file__).resolve().parent.parent / "manager"
    if manager_dir.is_dir() and str(manager_dir) not in sys.path:
        sys.path.insert(0, str(manager_dir))


def byo_tls_pair() -> Optional[tuple[Path, Path]]:
    """The configured bring-your-own ``(cert, key)``, or ``None`` (issue #347).

    The manager's own reader (``tls_setup.get_tls_config``, the one
    ``setup_certificates`` uses), so launcher, container and manager cannot
    disagree. Only the choice is made here: ``setup_certificates`` also makes the
    self-signed pair, validates the certificate and changes the key's
    permissions, which stay the manager's job. Only one of the two set raises
    ``ValueError`` (there is no fall back to the self-signed pair).
    """
    _ensure_manager_on_syspath()
    from sethlans_manager.tls_setup import get_tls_config

    cert_file, key_file = get_tls_config(frozen_paths.get_manager_dir(), strict=True)
    if cert_file and key_file:
        return Path(cert_file), Path(key_file)
    return None


def _tls_choice() -> tuple[Path, Path, bool]:
    """``(cert, key, bring_your_own)``; the configuration is read once, here."""
    byo = byo_tls_pair()
    if byo is not None:
        return byo[0], byo[1], True
    _ensure_manager_on_syspath()
    from sethlans_manager.tls_setup import get_tls_dir

    manager_dir = frozen_paths.get_manager_dir()
    tls_dir = get_tls_dir(False, manager_dir, manager_dir.parent)
    return tls_dir / "cert.pem", tls_dir / "key.pem", False


def manager_tls_paths() -> tuple[Path, Path]:
    """``(cert, key)`` the manager serves: the bring-your-own pair, else the self-signed one."""
    cert_path, key_path, _byo = _tls_choice()
    return cert_path, key_path


def _ensure_tls() -> tuple[Path, Path, bool]:
    """Like :func:`ensure_manager_tls_cert`, plus whether the pair is bring-your-own."""
    from shared.cert_utils import generate_self_signed_cert

    cert_path, key_path, byo = _tls_choice()
    if not byo and not cert_path.exists():
        generate_self_signed_cert(cert_path, key_path)
        logger.info("Made the manager TLS certificate at %s", cert_path)
    return cert_path, key_path, byo


def ensure_manager_tls_cert() -> tuple[Path, Path]:
    """Make the self-signed pair when ``cert.pem`` is missing; return ``(cert, key)``.

    A bring-your-own pair is returned as it is, never made or replaced.
    """
    cert_path, key_path, _byo = _ensure_tls()
    return cert_path, key_path


def configured_public_port(ini_path=None) -> int:
    """The manager's public port, the reader the manager uses too (``shared.public_port``).

    ``SETHLANS_MANAGER_PORT``, then ``[server] port``, else 8080; a value that is
    not a port number raises ``ValueError`` (issue #371).
    """
    return manager_public_port(ini_path)


def caddy_loopback_port() -> int:
    """Caddy's loopback port: ``SETHLANS_MANAGER_CADDY_LOOPBACK_PORT``, else 8089.

    A value that is not a port number is an error, never a silent default.
    """
    raw = os.environ.get(CADDY_LOOPBACK_PORT_ENV, "").strip()
    if not raw:
        return CADDY_LOOPBACK_PORT
    if not (raw.isascii() and raw.isdigit() and 1 <= int(raw) <= 65535):
        raise ValueError(f"{CADDY_LOOPBACK_PORT_ENV}={raw!r} is not a port number")
    return int(raw)


def loopback_ports(ini_path=None) -> tuple[int, int, int]:
    """Our own loopback ports: Caddy's, Waitress public, Waitress internal."""
    _ensure_manager_on_syspath()
    from sethlans_manager.waitress_config import get_waitress_internal_port, get_waitress_public_port

    ini_path = settings_file.settings_path() if ini_path is None else Path(ini_path)
    return caddy_loopback_port(), get_waitress_public_port(ini_path), get_waitress_internal_port(ini_path)


def running_public_port() -> Optional[int]:
    """The public port of the Caddy we run now, or ``None`` when none runs."""
    supervisor = supervision.get_caddy_supervisor()
    if _current_kwargs is None or supervisor is None or not supervisor.is_running():
        return None
    return _current_kwargs["public_tls_port"]


def last_public_port() -> Optional[int]:
    """The public port of the last Caddy we started, running or not; ``None`` before the first."""
    return _last_port


def _template_kwargs(public_port: int, every_address: bool = False) -> dict:
    proxy_trust.ensure_secret()  # Caddy and the manager both inherit it (issue #420)
    cert_path, key_path, external = _ensure_tls()
    loopback, waitress_public, waitress_internal = loopback_ports()
    return {
        "public_tls_port": int(public_port),
        "loopback_plaintext_port": loopback,
        "waitress_public_port": waitress_public,
        "waitress_internal_port": waitress_internal,
        "cert_path": cert_path,
        "key_path": key_path,
        # The template checks that a self-signed pair lies inside this folder;
        # a bring-your-own pair may lie anywhere (issue #347).
        "manager_data_dir": cert_path.parent,
        "external_tls": external,
        "public_bind": "" if every_address else public_host.bind_line(public_host.bind_addresses()),
    }


def _caddyfile_path() -> Path:
    path = frozen_paths.get_identity_dir("manager") / "caddy" / "Caddyfile"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _launch(supervisor, kwargs: dict) -> None:
    from launcher.caddy_launcher import build_manager_caddy_supervisor

    if supervisor is None:
        supervisor = build_manager_caddy_supervisor(caddyfile_path=_caddyfile_path(), **kwargs)
        supervision.set_caddy_supervisor(supervisor)
        supervisor.start()
    else:
        supervisor.update_template_kwargs(**kwargs)
        supervisor.restart()


def start_or_retarget(port: int, *, every_address: bool = False) -> None:
    """Run Caddy with public port ``port``; restart only when its Caddyfile changes.

    ``every_address`` is setup's: ``[server] host`` is not read (module doc).
    Raises when Caddy cannot start: a manager without its public TLS
    listener cannot be reached.
    """
    global _current_kwargs, _last_port
    kwargs = _template_kwargs(port, every_address)
    supervisor = supervision.get_caddy_supervisor()
    if supervisor is not None and supervisor.is_running() and kwargs == _current_kwargs:
        return
    _current_kwargs = None
    try:
        _launch(supervisor, kwargs)
    except Exception as exc:
        logger.exception("Failed to start Caddy")
        print(f"\n[ERROR] Could not start Caddy on port {port}: {exc}\n", file=sys.stderr)
        raise
    _current_kwargs = kwargs
    _last_port = int(port)
    logger.info("Caddy serves port %d", port)


def stop_caddy(timeout: float = 5.0) -> None:
    """Stop the manager's Caddy if we run one; idempotent.

    While Windows ends the session its waits are shorter, and once the rest is left to Windows Caddy
    keeps running: a worker may still be handing its job back through it (#690).
    """
    global _current_kwargs
    if quit_state.left_to_windows():
        return
    _current_kwargs = None
    supervisor = supervision.take_caddy_supervisor()
    if supervisor is None:
        return
    try:
        supervisor.stop(timeout=timeout, not_after=quit_state.not_after)
    except Exception:
        logger.exception("Error stopping Caddy")


def _reset_for_tests() -> None:
    global _current_kwargs, _last_port
    _current_kwargs = None
    _last_port = None
