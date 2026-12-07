# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The zip the add-on writes passes the manager's scene zip rules (BA-ZIP-3, BA-ZIP-4).

The manager's own checker (``shared.archive_rules``) is the oracle: each zip
written here is opened with ``scene_zip.open_scene_zip``, and the add-on's
copy of the name rules is compared with the manager's name by name.
"""
import os
import threading
import zipfile

import pytest

from blender_addon.sethlans.core import zip_names, zip_package, zip_writer
from blender_addon.sethlans.core.errors import AddonError, Cancelled
from blender_addon.sethlans.core.zip_collect import ZipEntry, identity
from shared.archive_rules import scene_zip, zip_rules

from ._fakes import COPY_BYTES

MIB = 1024 * 1024


def _selection(tmp_path, files):
    """A ``Selection`` of ``{arcname: bytes}``, written under ``tmp_path/shot``."""
    entries = []
    for arcname, data in files.items():
        path = tmp_path / "shot" / arcname
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        entries.append(ZipEntry(str(path), arcname, len(data), identity(os.lstat(path))))
    return zip_package.Selection("shot.blend", entries)


def _build(tmp_path, files, **kwargs):
    packed = tmp_path / "packed.blend"
    packed.write_bytes(COPY_BYTES)
    out = tmp_path / "scene.zip"
    size = zip_package.build(_selection(tmp_path, files), str(packed), len(COPY_BYTES), str(out), **kwargs)
    return out, size


def _checked(path):
    """The manager's scan of the zip (raises when it would refuse it) and the method of each entry."""
    zf, scan = scene_zip.open_scene_zip(str(path))
    with zf:
        methods = {info.filename: info.compress_type for info in zf.infolist()}
        return scan, methods, {name: zf.read(name) for name in methods}


class TestWrite:
    def test_zip_passes_the_managers_rules_with_the_blend_named(self, tmp_path):
        """BA-ZIP-3 / BA-ZIP-4: the manager's own check accepts the zip; its only .blend is the packed copy under
        the .blend's name (the upload's blend_path); compressed formats and the packed copy are stored, other
        files deflated; every byte arrives."""
        files = {"seq/f_0001.png": b"\x89PNG" + bytes(64), "cache/a.bphys": b"points " * 40, "tex/c.1001.exr": b"e"}
        out, size = _build(tmp_path, files)
        scan, methods, data = _checked(out)
        assert scene_zip.blend_candidates(scan) == ("shot.blend",)
        assert methods == {"shot.blend": zipfile.ZIP_STORED, "seq/f_0001.png": zipfile.ZIP_STORED,
                           "cache/a.bphys": zipfile.ZIP_DEFLATED, "tex/c.1001.exr": zipfile.ZIP_STORED}
        assert data == dict(files, **{"shot.blend": COPY_BYTES})
        assert size == out.stat().st_size

    @pytest.mark.parametrize('files, stored', [
        ({"big.tga": bytes(2 * MIB), "small.bphys": b"varied data " * 100}, {"big.tga"}),
        ({"a.tga": bytes(900 * 1024), "b.tga": bytes(900 * 1024), "c.tga": bytes(900 * 1024)}, {"a.tga"}),
    ], ids=['entry-over-200', 'total-over-100'])
    def test_files_that_deflate_too_well_are_stored(self, tmp_path, files, stored):
        """BA-ZIP-3 (SC-ZIP-2 ratio rules): an entry of 1 MiB or more that deflates over 200 times, and the largest
        savings while the total ratio is over 100, are stored instead (black frames), so the manager accepts the
        zip; the other files stay deflated."""
        out, _size = _build(tmp_path, files)
        _scan, methods, data = _checked(out)
        assert {name for name, method in methods.items() if method == zipfile.ZIP_STORED} == stored | {"shot.blend"}
        assert data == dict(files, **{"shot.blend": COPY_BYTES})

    @pytest.mark.parametrize('case, error, text', [
        ('cancel', Cancelled, "Cancelled."),
        ('size-changed', AddonError, "A file changed while it was zipped: f.bin. Send again."),
        ('replaced', AddonError, "A file changed while it was zipped: f.bin. Send again."),
        ('unreadable', AddonError, "A file could not be read for the zip: f.bin."),
    ])
    def test_a_file_that_is_not_the_one_chosen_stops_the_zip(self, tmp_path, case, error, text):
        """BA-ZIP-3 / BA-UP-1: Cancel stops zipping between chunks; a file whose size changed, or that was replaced
        by another file (identity checked on the opened file), stops the send; a file that cannot be opened stops
        it with its name in the zip, not the system's message."""
        source = tmp_path / "f.bin"
        source.write_bytes(b"0123456789")
        chosen = identity(os.lstat(source))
        cancel = threading.Event()
        size = 5 if case == 'size-changed' else 10
        if case == 'cancel':
            cancel.set()
        elif case == 'replaced':
            other = tmp_path / "other.bin"
            other.write_bytes(b"0123456789")
            os.replace(other, source)
        elif case == 'unreadable':
            source.unlink()
        with pytest.raises(error) as caught:
            zip_writer.write([(str(source), "f.bin", size, False, chosen)], str(tmp_path / "out.zip"), cancel)
        assert caught.value.text == text


NAME_CASES = [  # one name per rule; test_rule_tables_match_the_managers keeps the tables themselves from drifting
    "seq/f_0001.png",  # valid, nested
    "x" * 255, "x" * 256,  # component length: the limit and one over
    "CON.png",  # device name
    "a./b",  # trailing dot (a trailing space is the same rule)
    "ABC~1.png",  # Windows short name
    "a:b",  # forbidden character
    "tab\tname",  # control character
    "/abs", "C:/x", "../x", "a//b", "a\\b",  # absolute, drive, '..', empty component, backslash
    "ß/Straße.png",  # Unicode fold
    "a/./b",  # single-dot component (separate from '..')
    "lpt¹.txt",  # superscript digit counts as a device number on Windows
    "ok~x.png",  # valid near-miss: keeps the short-name rule from over-matching
]


class TestNames:
    @pytest.mark.parametrize('name', NAME_CASES)
    def test_name_rules_agree_with_the_managers(self, name):
        """BA-ZIP-3: the add-on leaves out exactly the names the manager's rules refuse (SC-ZIP-2), and folds names
        the same way for the duplicate check."""
        try:
            zip_rules.normalize_relpath(name)
            manager_takes = True
        except ValueError:
            manager_takes = False
        assert (zip_names.name_problem(name) is None) == manager_takes
        if manager_takes:
            slashed = name.replace('\\', '/')  # the add-on's names always use '/'
            assert zip_names.fold_key(slashed) == zip_rules.fold_key(slashed)

    def test_rule_tables_match_the_managers(self):
        """BA-ZIP-3: the add-on's copy of the name rules keeps the manager's tables (reserved names, forbidden
        characters, short-name and drive patterns, the 255-character cap), so the two cannot drift apart."""
        pairs = [(zip_names._RESERVED, zip_rules._RESERVED), (zip_names._FORBIDDEN, zip_rules._FORBIDDEN),
                 (zip_names._SHORT_NAME.pattern, zip_rules._SHORT_NAME.pattern),
                 (zip_names._DRIVE.pattern, zip_rules._DRIVE.pattern),
                 (zip_names.MAX_COMPONENT, zip_rules.MAX_COMPONENT)]
        assert [mine for mine, _ in pairs] == [theirs for _, theirs in pairs]
