# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""Which files of the worker package Blender or Unreal runs, and are they in the worker's bundle (#722).

Another program needs such a script as a real file, but PyInstaller keeps a
package's modules inside its archive, so each one must be a data file in
``worker.spec``. The scripts are found in the worker's source, not listed.
A ``.py`` file of the package is one when it

* imports ``bpy`` or ``unreal`` (only Blender or Unreal can run it),
* sits in a folder with no ``__init__.py`` (never collected as a module), or
* is named by a text constant (``'name.py'``, ``'folder/name.py'``, also with a leading slash)
  anywhere in the package, whichever module builds the path.

Not found: a script none of these holds for, such as one written without
the two imports whose name is put together at run time or whose path is
taken from ``module.__file__``.

Used by the unit test of the spec and by ``tools/setup_smoke.py`` on the
built bundle. Stdlib only.
"""

from __future__ import annotations

import ast
import pathlib

WORKER_DIR = pathlib.Path(__file__).resolve().parent.parent / "worker"
PACKAGE = "sethlans_worker_agent"
HOST_MODULES = frozenset({"bpy", "unreal"})
# PyInstaller's contents folder of a one-dir bundle: ``sys._MEIPASS``, which a module's ``__file__`` starts with.
CONTENTS_DIR = "_internal"


def _imports(node: ast.AST) -> set[str]:
    """The top-level modules one import statement names."""
    if isinstance(node, ast.Import):
        return {alias.name.partition(".")[0] for alias in node.names}
    if isinstance(node, ast.ImportFrom) and node.module and not node.level:
        return {node.module.partition(".")[0]}
    return set()


def handed_over_scripts(worker_dir: pathlib.Path = WORKER_DIR) -> list[str]:
    """The scripts, as sorted ``/`` paths relative to ``worker_dir``: also their place in the bundle."""
    found: set[str] = set()
    named: set[str] = set()
    files: list[str] = []
    for path in sorted((worker_dir / PACKAGE).rglob("*.py")):
        rel = path.relative_to(worker_dir).as_posix()
        files.append(rel)
        nodes = list(ast.walk(ast.parse(path.read_bytes(), str(path))))
        if (not (path.parent / "__init__.py").is_file()
                or any(HOST_MODULES & _imports(node) for node in nodes)):
            found.add(rel)
        named.update(node.value.replace("\\", "/").removeprefix("/") for node in nodes
                     if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.endswith(".py"))
    return sorted(found | {rel for rel in files if any(rel.endswith("/" + name) for name in named)})


def bundle_problems(worker_bundle: pathlib.Path, worker_dir: pathlib.Path = WORKER_DIR) -> list[str]:
    """Each script that is not a file where the worker in ``worker_bundle`` (``<bin-root>/worker``) looks for it."""
    scripts = handed_over_scripts(worker_dir)
    if not scripts:
        return [f"found no script for Blender or Unreal in {worker_dir}"]
    contents = worker_bundle / CONTENTS_DIR
    return [f"{contents / rel} is missing" for rel in scripts if not (contents / rel).is_file()]
