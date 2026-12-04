# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Download and unpack the Blender builds the add-on probe runs (Blender add-on spec, chunk 0).

Usage::

    python tools/blender_addon_probe/fetch_blender.py --dest temp/blender_probe 4.2 4.5 5

Each argument is a series (``4.2``) whose newest patch is taken, a full
version (``4.5.17``), or a major version (``5``) meaning its newest series.
The build comes from ``shared.blender_sources``: the official release list,
the published SHA-256 checked while downloading (and again for an archive
already in ``<dest>/_downloads``, such as a CI cache). Each build is unpacked into
its own new folder ``<dest>/<version>/``; the script prints one line per
build, ``<version> <path of the Blender executable>``, and nothing is
installed system-wide. ``--resolve-only`` prints the full versions only.
"""

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from shared.blender_sources import (  # noqa: E402
    SOURCES_ENV, current_platform_id, download_build, find_build, is_version, latest_patch, list_series,
)

# blender.org only, and never a source list from a sethlans.ini of this machine.
BLENDER_ORG = "https://download.blender.org/release/"

EXECUTABLE = {"windows": "blender.exe", "linux": "blender", "macos": "Blender.app/Contents/MacOS/Blender"}


def resolve(wanted, series=None):
    """The full version for ``wanted``: a version, a series or a major version."""
    if is_version(wanted):
        return wanted
    if "." not in wanted:
        series = series if series is not None else list_series()
        same = [s for s in series if s.split(".")[0] == wanted]
        if not same:
            raise SystemExit("no Blender series %s.x is listed" % wanted)
        wanted = same[-1]
    return latest_patch(wanted)


def _inside(root, name):
    """True when the archive member ``name`` stays inside ``root``."""
    target = (root / name).resolve()
    return target == root or root in target.parents


def unpack_zip(archive, dest):
    """Unpack a Windows ``.zip``; refuse a member that leaves ``dest``."""
    with zipfile.ZipFile(archive) as zf:
        bad = [n for n in zf.namelist() if not _inside(dest.resolve(), n)]
        if bad:
            raise SystemExit("unsafe archive member %r" % bad[0])
        zf.extractall(dest)


def unpack_tar(archive, dest):
    """Unpack a Linux ``.tar.xz`` with the ``data`` filter."""
    with tarfile.open(archive) as tf:
        tf.extractall(dest, filter="data")


def unpack_dmg(archive, dest):
    """Copy ``Blender.app`` out of a macOS ``.dmg`` (mounted read-only, then detached)."""
    mount = dest / "_mount"
    mount.mkdir()
    subprocess.run(["hdiutil", "attach", "-nobrowse", "-readonly", "-mountpoint", str(mount), str(archive)],
                   check=True, stdout=subprocess.DEVNULL)
    try:
        subprocess.run(["cp", "-R", str(mount / "Blender.app"), str(dest / "Blender.app")], check=True)
    finally:
        subprocess.run(["hdiutil", "detach", str(mount)], check=True, stdout=subprocess.DEVNULL)
    mount.rmdir()


def sha256_of(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def find_executable(dest, os_name):
    """The Blender executable under ``dest`` (one folder level down for zip and tar)."""
    rel = EXECUTABLE[os_name]
    for candidate in [dest / rel] + sorted(p / rel for p in dest.iterdir() if p.is_dir()):
        if candidate.is_file():
            return candidate
    raise SystemExit("no %s under %s" % (rel, dest))


def fetch(version, dest_root, platform_id):
    """Download, verify and unpack ``version``; return the executable's path."""
    os_name = platform_id.split("-")[0]
    dest = dest_root / version
    if dest.is_dir():
        try:
            return find_executable(dest, os_name)
        except SystemExit:
            shutil.rmtree(dest)
    entry = find_build(version, platform_id)
    downloads = dest_root / "_downloads"
    archive = downloads / entry.file
    if archive.is_file() and sha256_of(archive) != entry.sha256.lower():
        archive.unlink()  # a cached archive is checked again; a changed one is fetched anew
    if not archive.is_file():
        archive = download_build(entry, downloads)  # SHA-256 checked against the published sums
    dest.mkdir(parents=True)
    {"windows": unpack_zip, "linux": unpack_tar, "macos": unpack_dmg}[os_name](archive, dest)
    return find_executable(dest, os_name)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dest", required=True, type=Path)
    parser.add_argument("--platform", default=current_platform_id())
    parser.add_argument("--resolve-only", action="store_true", help="print the full versions and stop")
    parser.add_argument("versions", nargs="+")
    args = parser.parse_args(argv)
    os.environ[SOURCES_ENV] = BLENDER_ORG
    series = list_series()
    versions = [resolve(wanted, series) for wanted in args.versions]
    if args.resolve_only:
        print(" ".join(versions))
        return
    args.dest.mkdir(parents=True, exist_ok=True)
    for version in versions:
        print(version, fetch(version, args.dest.resolve(), args.platform), flush=True)


if __name__ == "__main__":
    main()
