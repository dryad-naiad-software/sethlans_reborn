# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zip entries and zip files that break (or keep) the worker's rules, for the Unreal plugin's mirror and zip
check tests (UP-ZIP-3, UP-ZIP-5, tests 13, 18, 19). Not a test module.

A ``Spec`` stands for one entry. ``fake_zip`` makes an object with ``infolist()`` from specs (any attribute can
be set); ``real_zip`` writes a real zip, for the specs a real ``zipfile`` can write (``Spec.real``).
"""
import dataclasses
import io
import stat
import struct
import zipfile
import zlib

MIB = 1024 * 1024
REG = (stat.S_IFREG | 0o644) << 16
DIR = (stat.S_IFDIR | 0o755) << 16
DEFLATED, STORED = zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED


@dataclasses.dataclass
class Spec:
    name: str
    data: bytes = b"x"
    method: int = DEFLATED
    system: int = 3
    attr: int = REG
    flags: int = 0
    size: int | None = None
    packed: int | None = None
    real: bool = True


def folder(name, **kw):
    return Spec(name, b"", attr=DIR, **kw)


class FakeZip:
    def __init__(self, infos):
        self._infos = infos

    def infolist(self):
        return self._infos


def fake_info(spec):
    info = zipfile.ZipInfo(spec.name)
    info.compress_type, info.create_system, info.external_attr, info.flag_bits = (
        spec.method, spec.system, spec.attr, spec.flags)
    info.file_size = len(spec.data) if spec.size is None else spec.size
    packed = len(zlib.compress(spec.data, 1)) if spec.method == DEFLATED else len(spec.data)
    info.compress_size = packed if spec.packed is None else spec.packed
    return info


def fake_zip(specs):
    return FakeZip([fake_info(spec) for spec in specs])


def real_zip(specs):
    """The bytes of a real zip of ``specs`` (only those with ``real``)."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        for spec in specs:
            info = zipfile.ZipInfo(spec.name, (2020, 1, 1, 0, 0, 0))
            info.compress_type, info.create_system, info.external_attr = spec.method, spec.system, spec.attr
            zf.writestr(info, spec.data)
    return buffer.getvalue()


FILLER = Spec("filler.bin", method=STORED, size=100 * MIB, packed=100 * MIB, real=False)
ZEROS_2M = b"\0" * (2 * MIB)

# rule -> [(specs, refused, max_uncompressed or None)]
CASES = {
    "names": [([Spec(name)], False, None) for name in ("a.txt", "Content/Maps/Main.umap", "a b.txt", "\u00fc/\u00e9.uasset",
                                                       "a\\b")]
    + [([folder("d/"), Spec("d/f")], False, None)]
    + [([Spec(name)], True, None) for name in (
        "/abs", "../x", "a/../b", "./a", "a//b", "C:/x", "C:x", "//srv/x", "a:b", "a<b", 'a"b', "a|b", "a?b", "a*b", "con",
        "CON.txt", "a/nul.x", "COM1", "lpt9.log", "com\u00b9", "a.", "a ", "dir./f", "a~1", "x/~9y", "n" * 256,
        "..\\x", "\\abs", "a\x01b", "a\x7fb")]
    + [([Spec(name, real=False)], True, None) for name in ("", "a\x00b", "\\\\srv\\x")],
    "modes": [
        ([Spec("l", attr=stat.S_IFLNK << 16)], True, None), ([Spec("l", attr=stat.S_IFLNK << 16, system=0)], True, None),
        ([Spec("p", attr=stat.S_IFIFO << 16)], True, None), ([Spec("c", attr=stat.S_IFCHR << 16)], True, None),
        ([Spec("p", attr=stat.S_IFIFO << 16, system=0)], False, None), ([Spec("n", attr=0o644 << 16)], False, None),
        ([Spec("r")], False, None), ([folder("d/")], False, None),
    ],
    "methods": [
        ([Spec("a", method=zipfile.ZIP_BZIP2)], True, None), ([Spec("a", method=zipfile.ZIP_LZMA)], True, None),
        ([Spec("a", method=99, real=False)], True, None), ([Spec("a", method=STORED)], False, None),
        ([Spec("a")], False, None),
    ],
    "encryption": [([Spec("a", flags=1, real=False)], True, None), ([Spec("a", flags=0x800, real=False)], False, None)],
    "directory data": [([folder("d/", size=1, real=False)], True, None)],
    "entry ratio": [
        ([FILLER, Spec("z", size=2 * MIB, packed=10000, real=False)], True, None),
        ([FILLER, Spec("z", size=2 * MIB, packed=10486, real=False)], False, None),
        ([FILLER, Spec("z", size=MIB, packed=1, real=False)], True, None),
        ([FILLER, Spec("z", size=MIB - 1, packed=1, real=False)], False, None),
        ([Spec("zeros.bin", ZEROS_2M)], True, None),
    ],
    "total ratio": [
        ([Spec(name, size=600 * 1024, packed=6 * 1024, real=False) for name in "ab"], False, None),
        ([Spec("a", size=600 * 1024, packed=5 * 1024, real=False), Spec("b", size=600 * 1024, packed=5 * 1024, real=False)],
         True, None),
        ([Spec(f"z{n}.bin", b"\0" * (300 * 1024)) for n in range(10)], True, None),
    ],
    "total size": [([Spec("a", size=100, real=False)], False, 100), ([Spec("a", size=100, real=False)], True, 99)],
    "clashes": [
        ([Spec("a.txt"), Spec("A.TXT")], True, None), ([folder("a/"), folder("A/")], True, None),
        ([Spec("a"), Spec("a/b")], True, None), ([Spec("A"), Spec("a/b")], True, None),
        ([folder("a/"), Spec("A")], True, None),
        ([Spec("\u00e9"), Spec("e\u0301")], True, None), ([folder("a/"), Spec("a/b")], False, None),
        ([Spec("\u00df"), Spec("SS")], False, None), ([Spec("a/b"), Spec("a/c")], False, None),
        ([folder("dir/"), Spec("DIR/f")], False, None),
    ],
}


def eocd_parts(data):
    """``(position, fields)`` of the End Of Central Directory record of the zip bytes ``data``."""
    pos = data.rfind(b"PK\x05\x06")
    return pos, list(struct.unpack("<4s4H2LH", data[pos:pos + 22]))


def with_eocd(data, **changes):
    """``data`` with fields of its EOCD changed (names: disk, disk_cd, entries_disk, entries, cd_size, cd_offset)."""
    pos, fields = eocd_parts(data)
    names = ("sig", "disk", "disk_cd", "entries_disk", "entries", "cd_size", "cd_offset", "comment")
    for key, value in changes.items():
        fields[names.index(key)] = value
    return data[:pos] + struct.pack("<4s4H2LH", *fields) + data[pos + 22:]


def zip64(data, entries=None, cd_size=None, extra=0):
    """``data`` with its EOCD turned into a Zip64 one (record, locator, EOCD with the marker values)."""
    pos, fields = eocd_parts(data)
    count = fields[4] if entries is None else entries
    size = fields[5] if cd_size is None else cd_size
    record = struct.pack("<4sQ2H2L4Q", b"PK\x06\x06", 44 + extra, 45, 45, 0, 0, count, count, size, fields[6])
    locator = struct.pack("<4sLQL", b"PK\x06\x07", 0, pos, 1)
    marker = struct.pack("<4s4H2LH", b"PK\x05\x06", 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    return data[:pos] + record + b"\0" * extra + locator + marker


def precheck_blobs():
    """``{id: bytes}`` of zips and broken zips for the End Of Central Directory pre-check."""
    good = real_zip([Spec("a"), Spec("b/c")])
    with_comment = good[:-2] + struct.pack("<H", 5) + b"hello"
    blobs = {
        "good": good, "empty": real_zip([]), "comment": with_comment, "zip64": zip64(good),
        "zip64 extra data": zip64(good, extra=3), "junk in front": b"JUNK" + good,
        "too small": good[:10], "no record": b"x" * 100, "cut off": good[:-5],
        "multi disk": with_eocd(good, disk=1), "disk of directory": with_eocd(good, disk_cd=1),
        "entries differ": with_eocd(good, entries_disk=1), "more declared": with_eocd(good, entries_disk=9, entries=9),
        "too many declared": zip64(good, entries=200_001), "directory too big": with_eocd(good, cd_size=65 * MIB),
        "directory beyond": with_eocd(good, cd_offset=0xFFFFF), "directory size": with_eocd(good, cd_size=10),
        "bad header": good.replace(b"PK\x01\x02", b"PK\x01\x09"),
        "locator without record": good[:good.rfind(b"PK\x05\x06")] + struct.pack("<4sLQL", b"PK\x06\x07", 0, 5, 1)
        + good[good.rfind(b"PK\x05\x06"):],
        "record disk": zip64(good).replace(struct.pack("<2L", 0, 0) + struct.pack("<Q", 2), struct.pack("<2L", 1, 0)
                                           + struct.pack("<Q", 2), 1),
    }
    return blobs
