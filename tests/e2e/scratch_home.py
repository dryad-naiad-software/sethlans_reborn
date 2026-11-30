# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Per-user folders of an e2e subprocess, all under the test's scratch root (#387).

Every location a Sethlans component (``shared.settings_file.get_settings_dir``,
``shared.frozen_paths``), Blender or Caddy derives from the user's profile is
pointed below ``root``, in the layout of the launcher loop harness
(``tests/integration/launcher/_loop_harness.py``): the home folder is
``<root>/home``, each profile variable gets ``<root>/home/<NAME>``, and the
settings folder is ``<root>/settings`` unless the caller names another
folder under ``root``. Path overrides inherited from the shell that started
pytest (``INHERITED_PATH_VARS``) are dropped first, so nothing in the
subprocess can fall back to the real per-user Sethlans folder. There is no
opt-out.
"""

from pathlib import Path

SETTINGS_DIR_VAR = "SETHLANS_SETTINGS_DIR"
# ``Path.home()`` reads HOME on POSIX and USERPROFILE on Windows.
HOME_VARS = ("HOME", "USERPROFILE")
PROFILE_VARS = (
    "LOCALAPPDATA", "APPDATA",
    "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME",
)
# Every variable that names a per-user location; all must lie under the root.
PER_USER_VARS = (SETTINGS_DIR_VAR,) + HOME_VARS + PROFILE_VARS
# Path overrides the product reads (``SETHLANS_*`` names that move the
# settings file, a data, media, TLS, Caddy or Unreal cache folder, or a
# certificate elsewhere). A builder that wants one sets it again, under the
# root, after ``apply``.
INHERITED_PATH_VARS = (
    "SETHLANS_SETTINGS_FILE", "SETHLANS_DATA_ROOT",
    "SETHLANS_MANAGER_DATA_DIR", "SETHLANS_WORKER_DATA_DIR", "SETHLANS_MEDIA_ROOT",
    "SETHLANS_TLS_DATA_DIR", "SETHLANS_TLS_CERT_FILE", "SETHLANS_TLS_KEY_FILE",
    "SETHLANS_WORKER_TLS_DATA_DIR", "SETHLANS_WORKER_TLS_CERT_FILE", "SETHLANS_WORKER_TLS_KEY_FILE",
    "SETHLANS_MANAGER_CADDYFILE_PATH", "SETHLANS_MANAGER_CERT_PATH", "SETHLANS_MANAGER_KEY_PATH",
    "SETHLANS_WORKER_CADDYFILE_PATH", "SETHLANS_WORKER_CERT_PATH", "SETHLANS_WORKER_KEY_PATH",
    "SETHLANS_UNREAL_CACHE_DIR",
)


def apply(env, root, settings_dir=None):
    """Point every per-user location in ``env`` under ``root`` and make the folders; returns ``env``.

    ``settings_dir`` (default ``<root>/settings``) must lie under ``root``.
    """
    root = Path(root).resolve()
    settings = (root / "settings") if settings_dir is None else Path(settings_dir).resolve()
    if not settings.is_relative_to(root):
        raise ValueError(f"the settings folder {settings} is not under the scratch root {root}")
    for name in INHERITED_PATH_VARS:
        env.pop(name, None)
    home = root / "home"
    folders = {name: home for name in HOME_VARS}
    folders.update({name: home / name for name in PROFILE_VARS})
    folders[SETTINGS_DIR_VAR] = settings
    for name, folder in folders.items():
        folder.mkdir(parents=True, exist_ok=True)
        env[name] = str(folder)
    return env


def worker_identity_dir(root):
    """The worker's identity and data folder under a worker env built on ``root``."""
    return Path(root).resolve() / "settings" / "worker"
