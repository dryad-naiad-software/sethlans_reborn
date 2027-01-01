# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The tray is not built on Linux without the display libraries of Qt (issue #910).

Qt's X11 plug-in needs a few small libraries that many systems do not have
installed. PyInstaller only warns when the build machine lacks one, and the
finished tray then does not start on an X11 desktop that lacks it too.

:func:`check_platform_libraries` asks PyInstaller's own analysis again for the
platform plug-ins in the bundle (it keeps no list of what it did not find) and
stops the build with the names of the missing packages. Libraries PyInstaller leaves to the user's system on purpose
(OpenGL, libxcb itself, Wayland) do not count.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project imports.
"""

from __future__ import annotations

import os
from typing import Callable, Iterable, Optional, Tuple

PLUGINS = "/plugins/platforms/"
X11_PLUGIN = "libqxcb.so"

# Debian's and Ubuntu's package by library; the Linux job of build-installers.yml installs these.
PACKAGES = {
    "libxcb-cursor.so.0": "libxcb-cursor0",
    "libxcb-icccm.so.4": "libxcb-icccm4",
    "libxcb-image.so.0": "libxcb-image0",
    "libxcb-keysyms.so.1": "libxcb-keysyms1",
    "libxcb-render-util.so.0": "libxcb-render-util0",
    "libxcb-shape.so.0": "libxcb-shape0",
    "libxcb-util.so.1": "libxcb-util1",
    "libxcb-xkb.so.1": "libxcb-xkb1",
    "libxkbcommon-x11.so.0": "libxkbcommon-x11-0",
}


def check_platform_libraries(binaries: Iterable[Tuple[str, str, str]],
                             get_imports: Callable[[str], Iterable[Tuple[str, Optional[str]]]],
                             include_library: Callable[[str], bool]) -> None:
    """Stop the build when a platform plug-in in ``binaries`` needs a library that was not found.

    ``get_imports`` and ``include_library`` are PyInstaller's (``depend.bindepend``, ``depend.dylib``).
    """
    shipped = {os.path.basename(name): (name, source) for name, source, _ in binaries}
    if X11_PLUGIN not in shipped:
        raise SystemExit(f"Qt's X11 plug-in {X11_PLUGIN} is not in the tray bundle; the tray would not start on X11.")
    missing = {os.path.basename(library)
               for name, source in shipped.values() if PLUGINS in name
               for library, found in get_imports(source) if not found and include_library(library)} - set(shipped)
    if missing:
        packages = " ".join(PACKAGES[library] for library in sorted(missing) if library in PACKAGES)
        raise SystemExit(f"Display libraries the tray needs are not installed here: {', '.join(sorted(missing))}.\n"
                         f"On Debian or Ubuntu: sudo apt-get install {packages or '(the packages that hold them)'}\n"
                         "Elsewhere, install the packages of your distribution that hold them.")
