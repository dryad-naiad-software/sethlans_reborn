# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic zip writer: the same members give the same bytes.

Standard library only. Used for archives a user downloads and may compare
or verify, such as the Blender add-on (``shared/blender_addon_build.py``).

Every member:

- is a regular file (no directory entries; ``zipfile`` and the tools that
  read these archives create folders from the names);
- is written in sorted name order (Python ``str`` order);
- has a forward-slash name, checked by :func:`check_name`;
- is dated 1980-01-01 00:00:00 (the earliest date a zip can hold);
- is made on "Unix" (``create_system = 3``) with permissions ``0o644``,
  whatever OS writes it, so a Windows build and a Linux build store the
  same header fields;
- is ``ZIP_DEFLATED`` at level :data:`COMPRESS_LEVEL`.

The deflate output comes from the ``zlib`` Python is built with, so two
Python builds with different ``zlib`` libraries can give different bytes
for the same input; the same Python always gives the same bytes.
"""

from __future__ import annotations

import io
import zipfile
from typing import BinaryIO, Mapping

FIXED_DATE = (1980, 1, 1, 0, 0, 0)
UNIX = 3
FILE_ATTR = 0o100644 << 16
COMPRESS_LEVEL = 9


class ZipNameError(ValueError):
    """A member name that is not a plain relative forward-slash path."""


def check_name(name: str) -> str:
    """Return ``name`` when it is a safe member name, else raise :class:`ZipNameError`.

    A safe name is a relative path of ``/``-separated parts, none of them
    empty, ``.`` or ``..``, with no backslash, no NUL and no drive colon.
    """
    if not isinstance(name, str) or not name:
        raise ZipNameError(f"zip member name must be a non-empty string: {name!r}")
    if "\\" in name or "\x00" in name or ":" in name:
        raise ZipNameError(f"zip member name has a backslash, NUL or colon: {name!r}")
    if any(part in ("", ".", "..") for part in name.split("/")):
        raise ZipNameError(f"zip member name is not a plain relative path: {name!r}")
    return name


def _member_info(name: str) -> zipfile.ZipInfo:
    info = zipfile.ZipInfo(name, date_time=FIXED_DATE)
    info.create_system = UNIX
    info.external_attr = FILE_ATTR
    info.compress_type = zipfile.ZIP_DEFLATED
    return info


def write_zip(handle: BinaryIO, members: Mapping[str, bytes]) -> None:
    """Write ``members`` (member name to file contents) as a zip to ``handle``.

    ``handle`` must be a seekable binary file opened for writing, so no
    member gets a data descriptor. Every name is checked first; a bad name
    raises :class:`ZipNameError` before anything is written.
    """
    names = sorted(check_name(name) for name in members)
    with zipfile.ZipFile(handle, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=COMPRESS_LEVEL) as zf:
        for name in names:
            zf.writestr(_member_info(name), bytes(members[name]),
                        compress_type=zipfile.ZIP_DEFLATED,
                        compresslevel=COMPRESS_LEVEL)


def zip_bytes(members: Mapping[str, bytes]) -> bytes:
    """Return ``members`` as deterministic zip bytes (see :func:`write_zip`)."""
    buffer = io.BytesIO()
    write_zip(buffer, members)
    return buffer.getvalue()


__all__ = [
    "COMPRESS_LEVEL",
    "FIXED_DATE",
    "ZipNameError",
    "check_name",
    "write_zip",
    "zip_bytes",
]
