# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The environment the launcher gives its children (FR-LN-7, FR-SF-1).

:func:`prepare_launcher_environment` runs once at launcher start:

* it removes the setup secrets from ``os.environ``, so no child and no
  Caddy inherits them (FR-LN-7): every ``SETHLANS_SETUP_*`` and every
  ``SETHLANS_ADMIN_*`` variable (the whole prefix, as
  ``sethlans_manager.migration_runner.child_env`` does: FR-LN-7 names the
  two password variables, and a stray ``SETHLANS_ADMIN_USERNAME`` alone
  would make every first start fail with exit 11), plus the tray's
  ``SETHLANS_TRAY_IPC_SECRET``, which only the tray gets, through
  ``extra``;
* it takes out what the launcher's own bundle put there (``shared.outside_env``,
  #831), so the browser starts with the system's libraries; our packed
  children set their own when they start;
* it exports the absolute ``SETHLANS_SETTINGS_FILE`` and
  ``SETHLANS_SETTINGS_DIR``, so every child resolves the same
  ``sethlans.ini`` and settings folder as the launcher. Before it exports, it
  notes whether the user had set either variable when the launcher started
  (:func:`launched_with_custom_settings`; only that yes or no is kept): the
  launcher's own export must never count as a custom settings location
  (FR-AL-3, start at login).

It returns the removed values. The one child allowed to see any of them
is ``run_manager --setup --answers`` (unattended setup,
``launcher.unattended``), which gets the ``SETHLANS_SETUP_*`` ones
(:func:`setup_answers_env`) through ``extra``; no other child gets them.

:func:`child_env` builds each child's environment: a copy of
``os.environ``, scrubbed again (nothing put back since start leaks),
the two settings variables, then ``extra`` (``SETHLANS_SETUP_PORT`` for
setup mode is added here, after the scrub).

Names are compared in upper case: Windows environment names are
case-insensitive, and on POSIX dropping a differently-cased copy is
harmless.
"""
from __future__ import annotations

import os
from typing import Mapping, MutableMapping, Optional

from shared import outside_env, proxy_trust, settings_file, start_failure
from shared.launcher_names import LAUNCHER_PID_ENV
from shared.manager_shutdown import REQUEST_FILE_ENV

SETUP_PREFIX = "SETHLANS_SETUP_"
SCRUB_PREFIXES = (SETUP_PREFIX, "SETHLANS_ADMIN_")
TRAY_SECRET_ENV = "SETHLANS_TRAY_IPC_SECRET"
# The proxy secret (issues #420, #561) reaches only Caddy (it inherits os.environ) and the manager or setup mode (extra).
# The start reason file is set per child by the launcher alone (#359).
# The launcher's PID is given to the children that watch it, never to Caddy (#610).
# The shutdown request file is the running manager's alone (#887).
SCRUB_NAMES = frozenset({TRAY_SECRET_ENV, proxy_trust.SECRET_ENV, start_failure.REASON_FILE_ENV, LAUNCHER_PID_ENV,
                         REQUEST_FILE_ENV})
_LOCATION_NAMES = (settings_file.SETTINGS_FILE_ENV, settings_file.SETTINGS_DIR_ENV)
_launched_with_custom = False  # set once by prepare_launcher_environment, before it exports


def is_scrubbed(name: str) -> bool:
    """True when ``name`` is a setup secret no child may inherit (FR-LN-7)."""
    upper = name.upper()
    return upper in SCRUB_NAMES or upper.startswith(SCRUB_PREFIXES)


def scrub(environ: MutableMapping[str, str]) -> dict:
    """Remove the setup secrets from ``environ`` in place; return what was removed."""
    removed = {name: environ[name] for name in list(environ) if is_scrubbed(name)}
    for name in removed:
        del environ[name]
    return removed


def settings_location() -> dict:
    """The absolute ``SETHLANS_SETTINGS_FILE`` and ``SETHLANS_SETTINGS_DIR``."""
    return {
        settings_file.SETTINGS_FILE_ENV: os.path.abspath(settings_file.settings_path()),
        settings_file.SETTINGS_DIR_ENV: os.path.abspath(settings_file.get_settings_dir()),
    }


def prepare_launcher_environment() -> dict:
    """Scrub ``os.environ`` and export the settings location, once at start.

    Returns the removed values (see the module doc).
    """
    global _launched_with_custom
    _launched_with_custom = any(os.environ.get(name) for name in _LOCATION_NAMES)
    removed = scrub(os.environ)
    outside_env.clean_this_process()
    os.environ.update(settings_location())
    return removed


def launched_with_custom_settings() -> bool:
    """True when the user had set a settings location in the environment the launcher started with (FR-AL-3).

    ``False`` before :func:`prepare_launcher_environment` ran. The launcher's own export is not counted.
    """
    return _launched_with_custom


def setup_answers_env(removed: Mapping[str, str]) -> dict:
    """The ``SETHLANS_SETUP_*`` values of ``removed``, for the unattended setup child only."""
    return {name: value for name, value in removed.items() if name.upper().startswith(SETUP_PREFIX)}


def child_env(extra: Optional[Mapping[str, str]] = None) -> dict:
    """A child's environment: scrubbed ``os.environ`` + settings location + ``extra``."""
    env = dict(os.environ)
    scrub(env)
    env.update(settings_location())
    if extra:
        env.update(extra)
    return env
