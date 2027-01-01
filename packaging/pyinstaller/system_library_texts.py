# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The licence texts of the system libraries in a Linux bundle (issue #909).

PyInstaller copies libraries of the build machine (libz, readline, GLib...)
into the bundle. On Debian and Ubuntu every installed package has its
licence in ``/usr/share/doc/<package>/copyright``, so dpkg is asked which
package each library comes from. Such a file often only points to a common
licence in ``/usr/share/common-licenses``; those texts are added too.

Nothing here stops a build: without dpkg, or for a library no package owns,
the library stays in the list that the build log shows.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project imports.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Set, Tuple

DOC = Path("/usr/share/doc")
COMMON = Path("/usr/share/common-licenses")
COMMON_NAME = re.compile(r"/usr/share/common-licenses/([A-Za-z0-9][A-Za-z0-9.-]*)")

Section = Tuple[str, str]


def _spellings(source: str) -> Set[str]:
    """The paths dpkg may know a file by: the link and its target, each with and without ``/usr``.

    ``/lib`` is a link to ``/usr/lib`` on today's systems, but dpkg only knows the path the package was made with.
    """
    paths = {source, os.path.realpath(source)}
    return paths | {path[4:] if path.startswith("/usr/") else f"/usr{path}" for path in paths}


def _owners(paths: Iterable[str]) -> Dict[str, str]:
    """Package name by path, for the paths dpkg knows; empty without dpkg."""
    program = shutil.which("dpkg-query")
    if program is None:
        return {}
    try:
        # It ends with 1 when it does not know one of the paths, and still prints the others.
        answer = subprocess.run([program, "-S", *sorted(paths)], capture_output=True, text=True, errors="replace",
                                timeout=60, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"dpkg-query did not run, so the system libraries have no licence text: {exc}")
        return {}
    owners = {}
    for line in answer.stdout.splitlines():
        # "zlib1g:amd64: /lib/x86_64-linux-gnu/libz.so.1", or several packages with ", " between them.
        packages, _, path = line.rpartition(": ")
        if packages and not re.match(r"(local )?diversion ", packages):
            owners[path] = packages.split(",")[0].split(":")[0]
    return owners


def _text(path: Path, read: Callable[[Path], str]) -> str:
    try:
        return read(path) if path.is_file() else ""
    except OSError:
        return ""


def _grouped(titles: Dict[str, str]) -> List[Tuple[str, str]]:
    """``(titles, text)`` with each text once, from text by title."""
    by_text: Dict[str, List[str]] = {}
    for title, text in sorted(titles.items()):
        by_text.setdefault(text, []).append(title)
    return [(", ".join(names), text) for text, names in by_text.items()]


def library_sections(files: Dict[str, str], read: Callable[[Path], str]) -> Tuple[List[Section], Set[str]]:
    """Sections for the libraries in ``files`` (name in the bundle by source path), and the names left without one."""
    spellings = {source: _spellings(source) for source in files}
    owners = _owners(set().union(*spellings.values())) if files else {}
    texts: Dict[str, str] = {}
    left = set()
    for source, name in files.items():
        package = next((owners[path] for path in sorted(spellings[source]) if path in owners), None)
        text = _text(DOC / package / "copyright", read) if package else ""
        if text:
            texts[package] = text
        else:
            left.add(name)
    sections = [(f"{names} (system library)", text) for names, text in _grouped(texts)]
    wanted = {name.rstrip(".-") for text in texts.values() for name in COMMON_NAME.findall(text)}
    common = {name: text for name in wanted if (text := _text(COMMON / name, read))}
    return sections + [(f"{names} (common licence named above)", text) for names, text in _grouped(common)], left
