# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``shared.deterministic_zip``: the same members give the same bytes (BA-AD-7).

Every member is a plain relative forward-slash name, written in sorted order
with fixed header fields, so a build on any OS at any time gives one zip.
"""

import io
import zipfile

import pytest

from shared.deterministic_zip import FIXED_DATE, ZipNameError, check_name, write_zip, zip_bytes

MEMBERS = {"b.py": b"print('b')\n", "core/a.py": b"A = 1\n", "LICENSE": b"licence text\n"}


@pytest.mark.parametrize("name", [
    "..", "a/../b", "./a", "a//b", "a/", "/abs/a.py", "a\\b.py", "C:/a.py", "a\x00b", "", b"a.py",
])
def test_check_name_refuses_unsafe_names(name):
    """BA-AD-7: traversal, backslash, absolute, drive, NUL and empty names never reach a zip."""
    with pytest.raises(ZipNameError):
        check_name(name)


@pytest.mark.parametrize("name", ["LICENSE", "core/net.py", "a.b/c_d-e.py"])
def test_check_name_returns_plain_relative_names(name):
    """BA-AD-7: plain relative forward-slash names pass unchanged."""
    assert check_name(name) == name


def test_insertion_order_does_not_change_the_bytes():
    """BA-AD-7: the same members in any order give the same bytes."""
    reordered = dict(reversed(list(MEMBERS.items())))
    assert zip_bytes(MEMBERS) == zip_bytes(reordered)


def test_members_are_sorted_files_with_fixed_header_fields():
    """BA-AD-7: sorted names, no directory entries, fixed date, Unix 0o644, deflated."""
    with zipfile.ZipFile(io.BytesIO(zip_bytes(MEMBERS))) as zf:
        infos = zf.infolist()
        assert [i.filename for i in infos] == ["LICENSE", "b.py", "core/a.py"]
        for info in infos:
            assert info.date_time == FIXED_DATE
            assert info.create_system == 3
            assert info.external_attr >> 16 == 0o100644
            assert info.compress_type == zipfile.ZIP_DEFLATED
            assert zf.read(info) == MEMBERS[info.filename]


def test_a_bad_name_writes_nothing():
    """BA-AD-7: names are checked before the first byte is written."""
    handle = io.BytesIO()
    with pytest.raises(ZipNameError):
        write_zip(handle, {"good.py": b"", "../evil.py": b""})
    assert handle.getvalue() == b""
