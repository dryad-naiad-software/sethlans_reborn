# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Privacy check for the scene fixtures: no build path, user or host name.

Also refused: a path that climbs with ``/..`` (``//../../Desktop/``) and the
usual home-folder names (Desktop, Documents, Downloads, AppData), in any case.

``make_fixtures.py`` runs it on every file it saves and on every member of
the zip. It runs in Blender's Python (3.11), which bundles ``zstandard``, and
in the test suite's Python 3.14, which has ``compression.zstd``.
Blender can leave old text after the NUL of a fixed-size string, so the
whole decompressed file is searched, except the DNA1 block (Blender's own
struct and field names).
"""

import getpass
import gzip
import io
import re
import socket
import zipfile
from pathlib import Path

FIXED = (b"_build", b"sethlans_reborn", b"/users/", b"\\users\\", b"/home/", b"\\home\\")
DRIVE_PATH = re.compile(rb"(?<![a-z0-9])[a-z]:[\\/][a-z0-9_. -]{4}")
# A path that climbs out of the fixture folder (``//../``), and a home folder's usual names.
CLIMB = re.compile(rb"[\\/]\.\.[\\/]")
HOME_FOLDER = re.compile(rb"[\\/](?:desktop|documents|downloads|appdata)(?=[\\/\x00])")
WINDOW = 12  # any 12 characters of the output folder's absolute path
_NEEDLES = set()


def configure(out, names=None):
    """Set the forbidden strings for fixtures written under ``out``.

    ``names`` are the user and host names to refuse; None (when building)
    takes this machine's home folder name, login and host name. A test that
    checks fixtures built elsewhere passes ``()``: this machine's names say
    nothing about them, and a short one may be an ordinary Blender word.
    """
    _NEEDLES.clear()
    _NEEDLES.update(FIXED)
    if names is None:
        names = (Path.home().name, getpass.getuser(), socket.gethostname())
    for name in names:
        if name:
            _NEEDLES.add(name.lower().encode("utf-8"))
    text = str(Path(out).resolve()).lower()
    for path in {text.replace("\\", "/"), text.replace("/", "\\")}:
        raw = path.encode("utf-8")
        _NEEDLES.update(raw[i:i + WINDOW] for i in range(max(1, len(raw) - WINDOW + 1)))


def decompress(data):
    """The plain bytes of a zstd, gzip or plain file."""
    if data[:4] == b"\x28\xb5\x2f\xfd":
        try:
            import zstandard  # bundled with Blender
        except ImportError:  # the test suite's Python 3.14 has zstd in the standard library
            from compression import zstd

            return zstd.decompress(data)
        reader = zstandard.ZstdDecompressor().stream_reader(io.BytesIO(data), read_across_frames=True)
        return reader.read()
    if data[:2] == b"\x1f\x8b":
        return gzip.decompress(data)
    return data


def problems(data):
    """Forbidden strings found in ``data`` (lower-cased, DNA1 left out)."""
    if not _NEEDLES:
        raise RuntimeError("fixture_privacy.configure() was not called")
    plain = decompress(data)
    cut = plain.rfind(b"SDNANAME")
    plain = (plain[:cut] if cut > 0 else plain).lower()
    found = sorted(n.decode("utf-8", "replace") for n in _NEEDLES if n in plain)
    for pattern in (DRIVE_PATH, CLIMB, HOME_FOLDER):
        found += [m.group().decode("latin-1") for m in pattern.finditer(plain)]
    return found


def check_bytes(name, data):
    """Raise if ``data`` holds a forbidden string; else return a report line."""
    found = problems(data)
    if found:
        raise RuntimeError("%s holds private text: %r" % (name, found[:5]))
    return "privacy ok: %s (%d bytes)" % (name, len(data))


def check_file(path):
    """Check a saved file, and each member of a zip; return the report lines."""
    path = Path(path)
    data = path.read_bytes()
    lines = [check_bytes(path.name, data)]
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as zf:
            lines += [check_bytes("%s:%s" % (path.name, i.filename), zf.read(i)) for i in zf.infolist()]
    return lines
