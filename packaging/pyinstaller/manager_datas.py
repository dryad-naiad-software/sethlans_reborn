# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Data files of the manager: those of its source folder, and Swagger UI.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project
imports.
"""

from __future__ import annotations

from pathlib import Path
from typing import Callable, List, Tuple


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


def swagger_ui_datas(project_root: Path, collect: Callable[..., List[Tuple[str, str]]]) -> List[Tuple[str, str]]:
    """``(source, destination dir)`` pairs for Swagger UI, which ``/api/docs/`` loads from the manager.

    ``collect`` is PyInstaller's ``collect_data_files``. The package's other
    viewer and the source maps stay out. Swagger UI's licence text lies among
    its files, but the package leaves out its notice, which the licence asks
    to pass on: ours goes to the bundle's ``licenses/`` folder, and a build
    without it stops.
    """
    notice = project_root / "packaging" / "licenses" / "swagger-ui-NOTICE.txt"
    if not notice.is_file():
        raise SystemExit(f"Licence notice missing: {notice}")
    files = collect("drf_spectacular_sidecar", includes=["static/*/swagger-ui-dist/*"], excludes=["**/*.map"])
    return files + [(str(notice), "licenses")]
