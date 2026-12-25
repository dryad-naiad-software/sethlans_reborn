# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Launcher-side Caddy supervisor driver (manager spec Phase 3).

Thin adapter: wires the shared :class:`shared.caddy_supervisor.CaddySupervisor`
to the manager Caddyfile template and the manager's env-var overlay.
Mirrors ``worker/sethlans_worker_agent/agent_caddy.py`` in shape.

Runtime flow:

1. :mod:`launcher.caddy_wiring` resolves ports + cert paths (from the
   settings file, the manager's TLS folder and the defaults in
   :mod:`launcher.setup_helpers`).
2. :func:`build_manager_caddy_supervisor` constructs the supervisor;
   :meth:`CaddySupervisor.start` templates the Caddyfile (native) or
   uses ``$SETHLANS_MANAGER_CADDYFILE_PATH`` verbatim (Docker).
3. A port change restarts it through
   :func:`launcher.caddy_wiring.start_or_retarget`.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Optional

from launcher import children_record
from shared.caddy_supervisor import CaddySupervisor
from shared.public_host import SETTING, PublicHostError

try:  # Source mode.
    from shared.frozen_paths import get_caddy_path
except ImportError:  # pragma: no cover - defensive
    from sethlans_manager.frozen_paths import get_caddy_path

logger = logging.getLogger(__name__)

# Env var whose presence switches the supervisor from templating a
# Caddyfile to using a pre-baked one (Docker images).
CADDYFILE_PATH_ENV = "SETHLANS_MANAGER_CADDYFILE_PATH"

# The placeholder of the public site's ``bind`` line in such a Caddyfile (#706).
PUBLIC_BIND_ENV = "SETHLANS_MANAGER_CADDY_PUBLIC_BIND"

# Mapping from manager ``render_manager_caddyfile`` kwarg names to the
# ``{$VAR}`` env-var names in the Docker manager Caddyfile. Used by
# the shared supervisor to overlay values onto Caddy's spawn env in
# the external-Caddyfile branch.
_MANAGER_ENV_OVERLAY = {
    "public_tls_port": "SETHLANS_MANAGER_CADDY_PUBLIC_TLS_PORT",
    "loopback_plaintext_port": "SETHLANS_MANAGER_CADDY_LOOPBACK_PORT",
    # Phase 5 canonical kwargs (Phase 7 removed the legacy aliases).
    "waitress_public_port":
        "SETHLANS_MANAGER_WAITRESS_PUBLIC_PORT",
    "waitress_internal_port":
        "SETHLANS_MANAGER_WAITRESS_LOOPBACK_PORT",
    "cert_path": "SETHLANS_MANAGER_CERT_PATH",
    "key_path": "SETHLANS_MANAGER_KEY_PATH",
    # A whole ``bind`` line, or empty for every address (#706).
    "public_bind": PUBLIC_BIND_ENV,
}


def _load_manager_renderer():
    """Import :func:`render_manager_caddyfile` with source tolerance.

    The manager module lives under ``manager/sethlans_manager/``;
    the launcher doesn't otherwise import from that namespace. The
    broadcaster supervisor already fixes ``sys.path`` to include
    ``manager/`` at launcher boot, so a plain import works once that
    has run. This helper is a small abstraction so callers get a
    clear import error message if the path hasn't been wired yet.
    """
    try:
        from sethlans_manager.caddy_template import render_manager_caddyfile
    except ImportError as exc:  # pragma: no cover - defensive
        raise RuntimeError(
            "sethlans_manager.caddy_template not importable; the "
            "launcher must add manager/ to sys.path before calling "
            "build_manager_caddy_supervisor()"
        ) from exc
    return render_manager_caddyfile


def _require_bind_placeholder(public_bind: str) -> None:
    """Refuse a pre-baked Caddyfile that would ignore the limit and listen on every address (#706)."""
    path = os.environ.get(CADDYFILE_PATH_ENV)
    if not (public_bind and path):
        return
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise PublicHostError(f"{SETTING} is set, but the Caddyfile {path} could not be read: {exc}") from exc
    if not any(f"{{${PUBLIC_BIND_ENV}" in line.partition("#")[0] for line in lines):
        raise PublicHostError(
            f"{SETTING} limits the manager's address, but the Caddyfile {path} does not use it. Put the line "
            f"{{${PUBLIC_BIND_ENV}}} first in its public site, or unset {SETTING}.")


def build_manager_caddy_supervisor(
    *,
    caddyfile_path: Path,
    public_tls_port: int,
    loopback_plaintext_port: int,
    cert_path: Path,
    key_path: Path,
    manager_data_dir: Path,
    waitress_public_port: int,
    waitress_internal_port: int,
    binary_path: Optional[Path] = None,
    external_tls: bool = False,
    public_bind: str = "",
) -> CaddySupervisor:
    """Construct a manager-flavoured :class:`CaddySupervisor`.

    Caller owns the supervisor's lifecycle (``start`` / ``stop`` /
    ``restart`` / ``error_event`` polling). This helper assembles
    the constructor args from launcher-side configuration.
    """
    _require_bind_placeholder(public_bind)
    resolved_binary = Path(binary_path) if binary_path else Path(
        get_caddy_path(),
    )
    template_kwargs = {
        "public_tls_port": public_tls_port,
        "loopback_plaintext_port": loopback_plaintext_port,
        "waitress_public_port": waitress_public_port,
        "waitress_internal_port": waitress_internal_port,
        "cert_path": cert_path,
        "key_path": key_path,
        "manager_data_dir": manager_data_dir,
        "external_tls": external_tls,
        "public_bind": public_bind,
    }
    return CaddySupervisor(
        binary_path=resolved_binary,
        caddyfile_path=caddyfile_path,
        caddyfile_renderer=_load_manager_renderer(),
        template_kwargs=template_kwargs,
        caddyfile_path_env=CADDYFILE_PATH_ENV,
        env_overlay_mapping=_MANAGER_ENV_OVERLAY,
        on_spawn=lambda proc: children_record.note(children_record.CADDY, proc),  # #610
    )
