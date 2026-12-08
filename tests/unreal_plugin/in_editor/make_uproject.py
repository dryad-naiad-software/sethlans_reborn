# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Write the empty ``.uproject`` of the plugin's throwaway test project (run before the editor starts; any Python 3.11+).

::

    python make_uproject.py <new project folder> [--name SethlansFixture] [--engine-association 5.8]

The folder must not exist yet, or be empty. The project has no content, no C++ modules and no plugin list, so the
Sethlans plugin is on only because it sits in the project's ``Plugins/`` folder with ``EnabledByDefault`` (UP-PL-1,
UP-CPP-1, UP-BLD-4). Copy the plugin into ``Plugins/``, then ``make_project.py`` fills the project inside the editor.

Refused, so a real project is never touched (hard rules for development and tests): a folder that already holds
files, and any path with a folder named ``Unreal Projects`` (where artists keep their projects).
"""

import argparse
import json
import re
import sys
from pathlib import Path

NAME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,39}$")
PROTECTED_FOLDER = "unreal projects"
DESCRIPTION = "Sethlans plugin test project (throwaway)"


def refuse_reason(folder: Path, name: str) -> str:
    """Why this folder or name is refused, or an empty string."""
    if not NAME_RE.fullmatch(name):
        return f"project name {name!r} must be a letter then up to 39 letters, digits or '_'"
    if any(part.lower() == PROTECTED_FOLDER for part in folder.resolve().parts):
        return f"{folder} lies in an 'Unreal Projects' folder; the test project goes in a scratch folder"
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
        return f"{folder} exists and is not an empty folder"
    return ""


def uproject_body(engine_association: str) -> dict:
    return {"FileVersion": 3, "EngineAssociation": engine_association, "Category": "",
            "Description": DESCRIPTION}


def write_uproject(folder: Path, name: str = "SethlansFixture", engine_association: str = "5.8") -> Path:
    """Create ``<folder>/<name>.uproject``; raises ``ValueError`` when refused."""
    reason = refuse_reason(folder, name)
    if reason:
        raise ValueError(reason)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.uproject"
    path.write_text(json.dumps(uproject_body(engine_association), indent=1) + "\n", encoding="utf-8")
    return path


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[1])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--name", default="SethlansFixture")
    parser.add_argument("--engine-association", default="5.8")
    args = parser.parse_args(argv)
    try:
        path = write_uproject(args.folder, args.name, args.engine_association)
    except ValueError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
