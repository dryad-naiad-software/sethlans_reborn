# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The C++ runtime stays out of the Linux worker bundle (UL-CARD-2).

A packaged worker loads the computer's own graphics drivers in a child of
itself (``--sethlans-vulkan-map``). PyInstaller's start code puts the bundle
first in the library path, so a driver would get the bundle's copies of what
it needs. A driver newer than the build machine does not load with an older
C++ runtime, and its card would be missing from the list. Every Linux system
with a graphics driver has these libraries. ``cryptography`` needs
``libgcc_s.so.1`` too, so a computer without a graphics driver must also have
it (every common distribution installs it as part of its base system).

PyInstaller itself already leaves out the graphics libraries (GL, DRM, XCB,
Wayland, the NVIDIA driver's own).

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project
imports.
"""

from __future__ import annotations

DRIVER_LIBRARIES = ("libstdc++.so", "libgcc_s.so")


def without_driver_libraries(binaries) -> list:
    """The ``(name in the bundle, source, type)`` entries that may be shipped."""
    return [entry for entry in binaries if not entry[0].rsplit("/", 1)[-1].startswith(DRIVER_LIBRARIES)]
