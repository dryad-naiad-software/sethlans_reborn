# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The build tool's own Linux isolation (UP-BLD-3): ``HOME``, ``TMPDIR`` and the ``XDG_*`` folders redirected into
the farm profile in scratch, so a build never reads or writes the artist's real per-user folders. The worker's
Unreal isolation is not changed; Linux Unreal workers have their own design."""
import os

from sethlans_worker_agent.unreal_executor import user_state

VARS = ("HOME", "TMPDIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_CACHE_HOME", "XDG_STATE_HOME")
USER_DIRS = 'XDG_DOCUMENTS_DIR="$HOME/Documents"\n'


def _folders(profile) -> dict:
    home = os.path.join(str(profile), "home")
    return {"HOME": home, "TMPDIR": os.path.join(str(profile), "tmp"),
            "XDG_CONFIG_HOME": os.path.join(home, ".config"),
            "XDG_DATA_HOME": os.path.join(home, ".local", "share"),
            "XDG_CACHE_HOME": os.path.join(home, ".cache"),
            "XDG_STATE_HOME": os.path.join(home, ".local", "state")}


def isolation_env(profile) -> dict:
    """The six redirected variables, as absolute paths under ``profile``."""
    return _folders(profile)


def prepare(profile) -> None:
    """Make the folders (``home/Documents`` too) and ``home/.config/user-dirs.dirs``, which ``xdg-user-dir`` reads
    so that Unreal's Documents folder stays in scratch."""
    folders = _folders(profile)
    for path in (*folders.values(), os.path.join(folders["HOME"], "Documents")):
        os.makedirs(path, exist_ok=True)
    with open(os.path.join(folders["XDG_CONFIG_HOME"], "user-dirs.dirs"), "w", encoding="utf-8", newline="\n") as fh:
        fh.write(USER_DIRS)


def check_env(env, profile) -> None:
    """Raise ``user_state.IsolationError`` unless all six variables are present and equal the profile's."""
    expected = _folders(profile)
    for name in VARS:
        if name not in env:
            raise user_state.IsolationError(f"refusing to start Unreal without {name} in its environment")
        if env[name] != expected[name]:
            raise user_state.IsolationError(f"refusing to start Unreal: {name} is not the build profile")
