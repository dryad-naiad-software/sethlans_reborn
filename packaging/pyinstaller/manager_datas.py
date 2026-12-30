# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Data files of the manager that come straight from its source folder.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project
imports.
"""

from __future__ import annotations

from pathlib import Path
from typing import List, Tuple


def manager_source_datas(manager_dir: Path) -> List[Tuple[str, str]]:
    """``(source, destination dir)`` pairs for our migrations and the built web app.

    Our in-tree ``workers`` app lives at ``manager/workers/`` and is only on
    ``sys.path`` via the spec's custom pathex. PyInstaller's
    ``collect_data_files`` runs in an isolated subprocess that does NOT
    inherit pathex, so ``import workers`` there fails and the helper silently
    skips the app with "not a package". The migration files are therefore
    listed directly.

    The Angular build output is left out when it has not been built.
    """
    migrations = manager_dir / "workers" / "migrations"
    datas = [(str(path), str(Path("workers") / "migrations")) for path in migrations.glob("*.py")]
    frontend = manager_dir / "frontend" / "dist"
    if frontend.exists():
        datas.append((str(frontend), "frontend/dist"))
    return datas
