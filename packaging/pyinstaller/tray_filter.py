# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Keep the tray and Qt out of the launcher, manager and worker bundles.

The tray (``shared.tray``, ``shared.run_tray``) is its own program,
built by ``tray_helper.spec``, the one bundle that carries PySide6. The
launcher has no splash window and imports no Qt, and the manager and
worker never import the tray. Their specs collect ``shared`` with
:func:`not_tray` as the ``collect_submodules`` filter and list
:data:`QT_EXCLUDES` in ``Analysis(excludes=...)``, so neither the tray
modules nor Qt reach those bundles.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project
imports.
"""

from __future__ import annotations

TRAY_MODULES = ("shared.tray", "shared.run_tray")
QT_EXCLUDES = ["PySide6", "shiboken6", *TRAY_MODULES]


def not_tray(name: str) -> bool:
    """True unless ``name`` is a tray module or one of its submodules."""
    return not any(name == module or name.startswith(module + ".") for module in TRAY_MODULES)
