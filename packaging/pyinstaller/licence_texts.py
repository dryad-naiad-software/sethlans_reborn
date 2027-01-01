# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
The licence texts of everything a bundle or image brings along (issue #903).

One plain text file, ``licenses/THIRD-PARTY-LICENSES.txt``, made at build
time from what is really there: Python, the installed packages, the npm
packages in the built web app, Caddy and OpenSSL.

* A spec calls :func:`licence_entries` with what PyInstaller's analysis
  found; only the packages whose files are in the bundle are listed.
* A Dockerfile runs this file as a program; an image holds every package
  installed in it.

The build stops when something has no licence text and :data:`BY_HAND` does
not give one. FFmpeg, the fonts and the benchmark scene have their texts
beside them and are not repeated here.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project imports.
"""

from __future__ import annotations

import argparse
import os
import platform
import re
import sys
from importlib.metadata import Distribution, distributions
from pathlib import Path
from typing import Dict, Iterable, List, NamedTuple, Optional, Tuple

TEXTS = Path(__file__).resolve().parent.parent / "licenses"
FILE_NAME = "THIRD-PARTY-LICENSES.txt"
RULE = "=" * 80
NPM_RULE = "-" * 80  # the line Angular puts between two packages

LICENCE_NAME = re.compile(r"(licen[sc]e|copying)", re.IGNORECASE)
NOTICE_NAME = re.compile(r"(notice|authors|copyright)", re.IGNORECASE)
# Only names a licence ("LicenseRef-Qt-Commercial.txt" points to a contract); it does not count as a text.
REFERENCE_NAME = re.compile(r"licenseref-", re.IGNORECASE)

Section = Tuple[str, str]


class ByHand(NamedTuple):
    """A remark and the files in ``packaging/licenses`` to add to a package's own texts."""

    remark: str
    files: Tuple[str, ...]


_GPL3 = "ffmpeg/COPYING.GPLv3"
_LGPL_REMARK = "The GNU LGPL version 3 is an addition to the GNU GPL version 3, so both texts are here."
_QT = ByHand(f"Used under the GNU LGPL version 3. {_LGPL_REMARK}", ("Qt-NOTICE.txt", "LICENSE.LGPLv3", _GPL3))

# What the packages do not bring themselves, by normalised package name ("npm/<name>" for the web app).
BY_HAND: Dict[str, ByHand] = {
    "pyside6-essentials": _QT,
    "shiboken6": _QT,
    "psycopg": ByHand(_LGPL_REMARK, (_GPL3,)),
    "psycopg-binary": ByHand(
        f"{_LGPL_REMARK}\nThis package also contains libpq (PostgreSQL licence, https://www.postgresql.org/) "
        "and OpenSSL\n(Apache License 2.0, https://www.openssl.org/).",
        (_GPL3, "PostgreSQL.txt", "Apache-2.0.txt")),
}
CADDY = ByHand("Caddy, a separate program, https://github.com/caddyserver/caddy\n"
               "Copyright 2015 Matthew Holt and The Caddy Authors", ("Apache-2.0.txt",))
# Parts that are no package, by the file name they have in a bundle.
BY_FILE_NAME = (
    ("Caddy", re.compile(r"caddy(\.exe)?$"), CADDY),
    ("OpenSSL", re.compile(r"lib(crypto|ssl)\b"), ByHand("https://www.openssl.org/", ("Apache-2.0.txt",))),
)


def _normalised(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _read(path: Path) -> str:
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("latin-1")
    return "\n".join(line.rstrip() for line in text.splitlines()).strip("\n")


def _by_hand_parts(entry: ByHand) -> List[str]:
    return [entry.remark, *(_read(TEXTS / name) for name in entry.files)]


def _join(parts: Iterable[str]) -> str:
    return f"\n\n{NPM_RULE}\n\n".join(parts)


def _real(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def python_section() -> Section:
    """Python's own licence: beside or in the standard library, or where Debian and Ubuntu put it."""
    library = Path(os.__file__).resolve().parent
    version = f"python{sys.version_info.major}.{sys.version_info.minor}"
    places = [folder / name for folder in (library.parent, library) for name in ("LICENSE.txt", "LICENSE")]
    places += sorted(Path("/usr/share/doc").glob(f"*{version}*/copyright"))
    found = next((place for place in places if place.is_file()), None)
    if found is None:
        raise SystemExit(f"No licence text of Python found in {library} or its parent folder.")
    return f"Python {platform.python_version()}", _read(found)


def package_section(dist: Distribution) -> Optional[Section]:
    """Title and texts of one installed package; ``None`` when it has no licence text."""
    parts, licensed = [], False
    for file in sorted(dist.files or (), key=str):
        name = file.name
        # Any .dist-info folder: a package can carry others inside it (setuptools/_vendor).
        if not (".dist-info/" in file.as_posix() and (LICENCE_NAME.match(name) or NOTICE_NAME.match(name))):
            continue
        path = Path(str(dist.locate_file(file)))
        text = "" if REFERENCE_NAME.match(name) or not path.is_file() else _read(path)
        if text:
            parts.append(f"{file.as_posix()}:\n\n{text}")
            licensed = licensed or bool(LICENCE_NAME.match(name))
    by_hand = BY_HAND.get(_normalised(dist.name))
    if by_hand:
        parts += _by_hand_parts(by_hand)
    return (f"{dist.name} {dist.version}", _join(parts)) if licensed or by_hand else None


def package_sections(dists: Iterable[Distribution]) -> List[Section]:
    """One section per package, in order of name; the build stops when one has no text."""
    sections, missing = [], []
    for dist in sorted({_normalised(d.name): d for d in dists}.items()):
        section = package_section(dist[1])
        if section:
            sections.append(section)
        else:
            missing.append(f"{dist[1].name} {dist[1].version}")
    if missing:
        raise SystemExit(f"No licence text in the installed package: {', '.join(missing)}. Put the text into {TEXTS} "
                         f"and name it in BY_HAND in {Path(__file__).name}.")
    return sections


def web_app_sections(dist_folder: Path) -> List[Section]:
    """The npm packages in the built web app, from the list Angular writes beside it."""
    source = dist_folder / "browser" / "3rdpartylicenses.txt"
    if not source.is_file():
        raise SystemExit(f"{source} not found; build the web app with `npm run build` (the production configuration).")
    sections, missing = [], []
    for block in _read(source).split(NPM_RULE):
        found = re.match(r"\s*Package: (\S+)\nLicense: ([^\n]*)", block)
        if not found:
            continue
        name, text = found[1], block[found.end():].strip("\n")
        by_hand = BY_HAND.get(f"npm/{name}")
        if text.strip() or by_hand:
            sections.append((f"{name} (web app)", _join(([text] if text.strip() else [])
                                                        + (_by_hand_parts(by_hand) if by_hand else []))))
        else:
            missing.append(name)
    if missing or not sections:
        raise SystemExit(f"No licence text in {source} for: {', '.join(missing) or 'any package'}. Put the text into "
                         f"{TEXTS} and name it in BY_HAND in {Path(__file__).name} as npm/<package>.")
    return sections


def bundled_packages(sources: Iterable[str], installed: Iterable[Distribution]) -> List[Distribution]:
    """The installed packages that own one of the source files; stops at a file in their folders nobody owns."""
    owners: Dict[str, Distribution] = {}
    roots = set()
    for dist in installed:
        root = _real(str(dist.locate_file("")))
        roots.add(root + os.sep)
        for file in dist.files or ():
            owners[os.path.normcase(os.path.normpath(os.path.join(root, str(file))))] = dist
    found, unknown = {}, set()
    for source in sources:
        path = _real(source)
        if path in owners:
            found[owners[path].name] = owners[path]
        elif "site-packages" in path and path.startswith(tuple(roots)):
            unknown.add(source)
    if unknown:
        raise SystemExit(f"Bundled files that belong to no installed package, so their licence is unknown: {sorted(unknown)}")
    return list(found.values())


def write_texts(target: Path, sections: List[Section]) -> Path:
    """Write the file: what is in it first, then the texts."""
    titles = "\n".join(f"  {title}" for title, _ in sections)
    head = ("Sethlans Reborn contains the software below. Each part has its own licence; the texts follow in this order."
            f"\n\n{titles}\n")
    body = "".join(f"\n{RULE}\n{title}\n{RULE}\n\n{text}\n" for title, text in sections)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(head + body, encoding="utf-8", newline="\n")
    print(f"Licence texts of {len(sections)} parts written to {target}:\n{titles}")
    return target


def licence_entries(tables: Iterable[Iterable[Tuple[str, str, str]]], work_dir: str,
                    web_app: Optional[Path] = None) -> List[Tuple[str, str, str]]:
    """The entry to add to ``a.datas``, from the tables of a PyInstaller analysis.

    PyInstaller itself is always listed: its start program is in every bundle.
    """
    entries = [entry for table in tables for entry in table]
    # A link's second field is its target inside the bundle; the file it points to has its own entry.
    sources = [source for _, source, kind in entries if kind != "SYMLINK" and source and os.path.isabs(source)]
    installed = list(distributions())
    packages = bundled_packages(sources, installed) + [d for d in installed if _normalised(d.name) == "pyinstaller"]
    sections = [python_section(), *package_sections(packages)]
    if web_app is not None and web_app.exists():
        sections += web_app_sections(web_app)
    names = [os.path.basename(name) for name, _, _ in entries]
    sections += [(title, _join(_by_hand_parts(texts))) for title, pattern, texts in BY_FILE_NAME
                 if any(pattern.match(name) for name in names)]
    written = write_texts(Path(work_dir) / FILE_NAME, sections)
    return [(str(Path("licenses") / FILE_NAME), str(written), "DATA")]


def main(argv: Optional[List[str]] = None) -> None:
    """For the Docker images: every package installed for this Python, Caddy, and the web app if given."""
    parser = argparse.ArgumentParser(description=main.__doc__)
    parser.add_argument("folder", type=Path, help="where to write the file")
    parser.add_argument("--web-app", type=Path, help="the dist folder of the built web app")
    args = parser.parse_args(argv)
    sections = [python_section(), *package_sections(distributions())]
    if args.web_app:
        sections += web_app_sections(args.web_app)
    sections.append(("Caddy", _join(_by_hand_parts(CADDY))))
    write_texts(args.folder / FILE_NAME, sections)


if __name__ == "__main__":
    main()
