# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The plugin's per-user folder and its safety check (UP-NET-2, UP-NET-3).

``user_folder`` follows the shape of the worker's data folder: Windows
``%LOCALAPPDATA%/Sethlans/unreal-plugin``, macOS
``~/Library/Application Support/Sethlans/unreal-plugin``, elsewhere
``$XDG_DATA_HOME/sethlans/unreal-plugin`` (when absolute) or
``~/.local/share/sethlans/unreal-plugin``.  A missing or relative
``LOCALAPPDATA`` on Windows is a refusal, never a fallback.

``check_folder`` runs before every read and write: the folder must not lie
inside the open project (the token would travel with the project), and the
shared store rules (inside the user's profile, owned by the user) hold.
"""

import ntpath
import os
import posixpath
import stat
import sys

from . import store
from .errors import StoreRefused

NO_LOCALAPPDATA_TEXT = "Windows gave no per-user data folder (LOCALAPPDATA), so Sethlans cannot keep its connection."
NO_HOME_TEXT = "The operating system gave no home folder, so Sethlans cannot keep its connection."
INSIDE_PROJECT_TEXT = "The Sethlans folder is inside this project; the token would travel with the project."
OUTBOX_NAME = "outbox"
NAME_SURROGATE = 0x20000000  # Windows reparse tag bit of symlinks, junctions and mount points


def _windows_folder(environ):
    base = environ.get('LOCALAPPDATA', '')
    if not base or not ntpath.splitdrive(base)[0] or not ntpath.isabs(base):
        raise StoreRefused(NO_LOCALAPPDATA_TEXT)
    return ntpath.join(base, 'Sethlans', 'unreal-plugin')


def user_folder(environ=os.environ, system=sys.platform, home=None):
    """The plugin's per-user folder for ``system`` (UP-NET-2); it is not created."""
    if system == 'win32':
        return _windows_folder(environ)
    home = os.path.expanduser('~') if home is None else home
    if not home or not posixpath.isabs(home):
        raise StoreRefused(NO_HOME_TEXT)
    if system == 'darwin':
        return posixpath.join(home, 'Library', 'Application Support', 'Sethlans', 'unreal-plugin')
    data = environ.get('XDG_DATA_HOME', '')
    if data and posixpath.isabs(data):
        return posixpath.join(data, 'sethlans', 'unreal-plugin')
    return posixpath.join(home, '.local', 'share', 'sethlans', 'unreal-plugin')


def ensure_folder(folder):
    """Make the folder (and missing parents); the folder itself is mode ``0o700``."""
    os.makedirs(folder, mode=0o700, exist_ok=True)


def _inside_project(folder, project_dir):
    """True when the folder, or a parent of its real path, is the project folder (compared by identity, so
    case-insensitive file systems and bind mounts count).  A missing project folder holds nothing."""
    try:
        project = os.stat(project_dir)
    except OSError:
        return False
    current = os.path.realpath(folder)
    while True:
        try:
            if os.path.samestat(os.stat(current), project):
                return True
        except OSError:
            pass
        parent = os.path.dirname(current)
        if parent == current:
            return False
        current = parent


def check_folder(folder, project_dir):
    """Raise ``StoreRefused`` when the folder is inside the open project, or the store rules refuse it.

    An empty ``project_dir`` skips the project part (the shared rules still run).
    """
    if project_dir and _inside_project(folder, project_dir):
        raise StoreRefused(INSIDE_PROJECT_TEXT)
    store.check_folder(folder)


def outbox(folder):
    """The folder of the child's work folders."""
    return os.path.join(folder, OUTBOX_NAME)


def resolve_inside(project_dir, entry):
    """``entry`` (absolute, or relative to the project folder, as the engine reads ``AdditionalPluginDirectories``)
    as a ``/``-separated path relative to the project folder (``""`` for the folder itself), or ``None`` when it
    lies outside.  Lexical only: no file is touched."""
    base = os.path.abspath(project_dir)
    full = os.path.abspath(os.path.join(base, entry))
    try:
        if os.path.commonpath([os.path.normcase(base), os.path.normcase(full)]) != os.path.normcase(base):
            return None
    except ValueError:  # another drive
        return None
    rel = os.path.relpath(full, base)
    return "" if rel == "." else rel.replace(os.sep, "/")


def is_link(info):
    """True for a symbolic link, a junction or another name-surrogate reparse point (an ``os.lstat`` result).

    A cloud placeholder (OneDrive files on demand) is a reparse point without the name-surrogate bit: not a link.
    """
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_reparse_tag', 0) & NAME_SURROGATE)
