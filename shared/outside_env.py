# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The environment for outside programs: as it was before our bundle changed it (#831).

A packed program changes its own environment, and what it starts inherits
that. An outside program (the system's FFmpeg, ``xdg-open``, a browser) then
loads our bundled libraries instead of its own and may not start at all.
What PyInstaller 6.19 does (``bootloader/src/pyi_main.c``,
``pyi_utils_posix.c`` and the runtime hook ``pyi_rth_pyside6.py``):

* Linux: the bootloader puts the bundle's ``_internal`` first in
  ``LD_LIBRARY_PATH`` and restarts the program. A value that was there before
  is kept in ``LD_LIBRARY_PATH_ORIG``. A bundle that another bundle started
  finds that one's folder there, so for the manager the "original" value can
  hold the launcher's ``_internal``: folders of our bundles are taken out of
  the restored value too.
* macOS: the bootloader changes nothing; the PySide6 hook (tray only) puts
  the bundle first in ``DYLD_LIBRARY_PATH``.
* Both: the PySide6 hook points ``QT_PLUGIN_PATH`` and ``QML2_IMPORT_PATH``
  into the bundle (a Qt program such as KDE's opener would load our plugins),
  and the bootloader keeps notes for itself in ``_PYI_*``. The notes must go
  together with the library path: they tell a child that is the same program
  that the library path is already set.

Our own packed programs need nothing from here: each sets its library path
itself when it starts, whatever it inherits (a different ``_PYI_ARCHIVE_FILE``,
or none, makes the bootloader begin anew).

From source and on Windows nothing changes. Everything else stays, so a caller
that keeps secrets from a child still removes them itself.
"""
import os
import platform
import sys
from typing import Callable, Mapping, Optional

from shared.frozen_paths import get_install_root, is_frozen

# The library search variables per ``platform.system()``. The worker's own clean-up uses them too.
LIBRARY_PATH_VARS = {
    'Linux': ('LD_LIBRARY_PATH',),
    'Darwin': ('DYLD_LIBRARY_PATH', 'DYLD_FALLBACK_LIBRARY_PATH'),
}
ORIGINAL_SUFFIX = '_ORIG'
QT_PATH_VARS = ('QT_PLUGIN_PATH', 'QML2_IMPORT_PATH')
BOOTLOADER_PREFIX = '_PYI_'


def drop_entries(value: str, unwanted: Callable[[str], bool], separator: str = os.pathsep) -> str:
    """The path list ``value`` without the entries for which ``unwanted`` is true."""
    return separator.join(entry for entry in value.split(separator) if not unwanted(entry))


def _bundle_folders() -> tuple:
    """This bundle's folder, and the folder that holds all our bundles."""
    folders = [getattr(sys, '_MEIPASS', '')]
    try:
        folders.append(str(get_install_root()))
    except RuntimeError:  # an unknown macOS layout: only this bundle's own folder is known
        pass
    return tuple(os.path.normpath(folder) for folder in folders if folder)


def _drop_bundle_entries(env: dict, name: str, folders: tuple) -> None:
    def in_bundle(entry: str) -> bool:
        path = os.path.normpath(entry) if entry else ''
        return any(path == folder or path.startswith(folder + os.sep) for folder in folders)

    kept = drop_entries(env[name], in_bundle)
    if kept:
        env[name] = kept
    else:
        del env[name]


def outside_env(base: Optional[Mapping[str, str]] = None) -> dict:
    """A copy of ``base`` (``os.environ`` when not given) for a program that is not ours (module doc)."""
    env = dict(os.environ if base is None else base)
    library_vars = LIBRARY_PATH_VARS.get(platform.system())
    if not is_frozen() or library_vars is None:
        return env
    for name in [name for name in env if name.startswith(BOOTLOADER_PREFIX)]:
        del env[name]
    folders = _bundle_folders()
    for name in library_vars:
        original = env.pop(name + ORIGINAL_SUFFIX, None)
        if original is not None:
            env[name] = original
    for name in (*library_vars, *QT_PATH_VARS):
        if name in env:
            _drop_bundle_entries(env, name, folders)
    return env


def clean_this_process() -> None:
    """Make ``os.environ`` itself the environment for outside programs.

    For ``webbrowser``, which starts programs and takes no environment. Call it
    once, before any thread starts (in the tray: once Qt has read its paths).
    This process keeps its own libraries: the system read the library path when
    the process began.
    """
    clean = outside_env()
    for name in [name for name in os.environ if name not in clean]:
        del os.environ[name]
    for name, value in clean.items():
        if os.environ.get(name) != value:
            os.environ[name] = value
