# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/zip_writer.py`` and ``core/share_target.py``: writing the project zip to the share (UP-ZIP-3)."""
import datetime
import errno
import hashlib
import os
import stat
import sys
import threading
import time
import zipfile
import zlib

import pytest

from shared.archive_rules import zip_scan as worker_scan
from tests.unit.blender_addon._fakes import dir_link

NOW = datetime.datetime(2026, 12, 11, 8, 30, 5, tzinfo=datetime.timezone.utc)
TOKEN = "0a1b2c3d"
NAME = "Shot-20261211-083005-0a1b2c3d.zip"
MIB = 1024 * 1024


@pytest.fixture(params=["path", "fd"])
def flavor(request, plugin):
    """The two share targets: ``lstat`` checks (Windows) and descriptors (POSIX; skipped where there are none)."""
    if request.param == "fd" and not plugin.core("share_target").use_descriptors():
        pytest.skip("this system has no dir_fd")
    return request.param == "fd"


@pytest.fixture
def share(tmp_path):
    folder = tmp_path / "share"
    folder.mkdir()
    return folder


@pytest.fixture
def make(plugin, tmp_path, share, flavor):
    """``make(files, **changes)`` walks a project of ``{relative path: bytes}`` and writes its zip to the share."""
    def run(files=None, upload="sethlans-uploads", times=None, **kwargs):
        project = tmp_path / "Shot"
        for rel, data in (files or {"Shot.uproject": b"{}", "Content/a.txt": b"hello " * 100}).items():
            path = project / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for rel, seconds in (times or {}).items():
            os.utime(project / rel, (seconds, seconds))
        walk = plugin.core("project_walk").walk(str(project))
        assert walk.findings == ()
        kwargs.setdefault("now", NOW)
        kwargs.setdefault("token", TOKEN)
        return plugin.core("zip_writer").write(walk, str(share), upload, "Shot", use_fd=flavor, **kwargs)
    return run


def test_the_zip_is_written_named_hashed_and_published(plugin, make, share):
    """UP-ZIP-3: name with stem, UTC time and 8 hex; ``archive_path`` share-relative; the recorded hash and size are
    the file's; data descriptors (the sink cannot seek); regular files mode 0644, real dates, level 1; no ``.part``."""
    seen = []
    written = make(on_part=lambda path: seen.append((path, os.path.exists(path))))
    target = share / "sethlans-uploads" / NAME
    assert (written.file_name, written.archive_path) == (NAME, f"sethlans-uploads/{NAME}")
    assert written.sha256 == hashlib.sha256(target.read_bytes()).hexdigest() and written.size == target.stat().st_size
    assert seen == [(str(share / "sethlans-uploads" / (NAME + ".part")), True)]
    assert sorted(os.listdir(share / "sethlans-uploads")) == [NAME]
    with zipfile.ZipFile(target) as zf:
        info = zf.getinfo("Shot/Content/a.txt")
        assert zf.namelist() == ["Shot/Content/a.txt", "Shot/Shot.uproject"]
        assert (info.create_system, info.external_attr >> 16, info.flag_bits & 0x8) == (3, stat.S_IFREG | 0o644, 0x8)
        assert info.compress_type == zipfile.ZIP_DEFLATED and zf.read(info) == b"hello " * 100
        level_one = zlib.compressobj(1, zlib.DEFLATED, -15)
        assert info.compress_size == len(level_one.compress(b"hello " * 100) + level_one.flush())
        assert worker_scan.scan(zf, 1 << 40).file_relpaths == ("Shot/Content/a.txt", "Shot/Shot.uproject")


@pytest.mark.parametrize(("seconds", "expected"), [
    (157766400, (1980, 1, 1, 0, 0, 0)), (0, (1980, 1, 1, 0, 0, 0)), (-5, (1980, 1, 1, 0, 0, 0)),
    (4_500_000_000, (2107, 12, 31, 23, 59, 58)), (10 ** 13, (2107, 12, 31, 23, 59, 58))])
def test_a_date_outside_a_zips_range_is_clamped(plugin, seconds, expected):
    """UP-ZIP-3: a file dated before 1980 (or after 2107, or before 1970) must not stop the send."""
    assert plugin.core("zip_writer").zip_date(seconds * 1_000_000_000) == expected


def test_a_walked_date_is_kept(plugin, make, share):
    """UP-ZIP-3: the entry carries the file's own modification time (local time, as ``zipfile`` does), not a fixed one."""
    stamp = 1_622_548_800
    written = make({"Shot.uproject": b"{}", "Old.txt": b"x"}, times={"Shot.uproject": stamp, "Old.txt": 157766400})
    with zipfile.ZipFile(share / written.archive_path) as zf:
        assert zf.getinfo("Shot/Shot.uproject").date_time == tuple(time.localtime(stamp))[:6]
        assert zf.getinfo("Shot/Old.txt").date_time == (1980, 1, 1, 0, 0, 0)


def test_a_highly_compressible_entry_restarts_stored(plugin, make, share, monkeypatch):
    """UP-ZIP-3: an entry of 1 MiB or more over the entry ratio is stored on the restart; others stay deflated
    (level-1 deflate gives about 100 on zeros, so the limit is lowered to 50 to reach the rule)."""
    monkeypatch.setattr(plugin.core("zip_writer"), "ENTRY_RATIO_LIMIT", 50)
    written = make({"Shot.uproject": b"{}", "Content/zeros.bin": b"\0" * (2 * MIB), "Content/a.txt": b"hello " * 100})
    with zipfile.ZipFile(share / written.archive_path) as zf:
        assert zf.getinfo("Shot/Content/zeros.bin").compress_type == zipfile.ZIP_STORED
        assert zf.getinfo("Shot/Content/a.txt").compress_type == zipfile.ZIP_DEFLATED


def test_a_running_total_over_the_limit_stores_only_the_entries_over_it(plugin, make, share, monkeypatch):
    """UP-ZIP-3 (v1.13): files each under 1 MiB pass the entry rule but not the total (limit lowered to 50, as above):
    the restart stores the entries whose own ratio is over it and keeps the others deflated."""
    monkeypatch.setattr(plugin.core("zip_writer"), "TOTAL_RATIO_LIMIT", 50)
    files = {f"Content/z{n}.bin": b"\0" * (300 * 1024) for n in range(5)}
    written = make(files | {"Shot.uproject": b"{}", "Content/a.txt": b"hello " * 100})
    with zipfile.ZipFile(share / written.archive_path) as zf:
        kinds = {info.filename.rsplit("/", 1)[-1]: info.compress_type for info in zf.infolist()}
        assert [kinds[f"z{n}.bin"] for n in range(4)] == [zipfile.ZIP_STORED] * 4
        assert kinds["a.txt"] == kinds["Shot.uproject"] == zipfile.ZIP_DEFLATED
        assert kinds["z4.bin"] == zipfile.ZIP_DEFLATED  # written after the breach, so it stays deflated (5c gatekeeper)
        assert worker_scan.scan(zf, 1 << 40)


def test_at_most_two_restarts_then_an_error(plugin, make, share, monkeypatch):
    """UP-ZIP-3: two offending entries need two restarts and pass; a third is the error, and the share is left clean."""
    monkeypatch.setattr(plugin.core("zip_writer"), "ENTRY_RATIO_LIMIT", 50)
    two = {"Shot.uproject": b"{}", **{f"Content/z{n}.bin": b"\0" * (2 * MIB) for n in range(2)}}
    assert make(two).size > 0
    three = {"Shot.uproject": b"{}", **{f"Content/y{n}.bin": b"\0" * (2 * MIB) for n in range(3)}}
    with pytest.raises(plugin.core("errors").AddonError, match="compression limits"):
        make(three, token="ffffffff")
    assert not [name for name in os.listdir(share / "sethlans-uploads") if "ffffffff" in name]


def test_a_file_that_changed_while_zipping_fails_the_send(plugin, make, share, monkeypatch):
    """UP-ZIP-3: size and time are read again after the file is written; any change fails, naming the count."""
    module = plugin.core("zip_writer")
    real = module._Pass.copy

    def change_then_copy(self, zf, entry, info):
        if entry.arcname.endswith("a.txt"):
            with open(entry.path, "ab") as handle:
                handle.write(b"more")
        return real(self, zf, entry, info)

    monkeypatch.setattr(module._Pass, "copy", change_then_copy)
    with pytest.raises(plugin.core("errors").AddonError, match="1 files changed while zipping. Wait until saving is done"):
        make()
    assert os.listdir(share / "sethlans-uploads") == []


def test_cancel_stops_and_removes_the_part(plugin, make, share):
    """UP-ZIP-3: the cancel event is checked between chunks; nothing is left on the share."""
    event = threading.Event()
    event.set()
    with pytest.raises(plugin.core("errors").Cancelled):
        make(cancel=event)
    assert os.listdir(share / "sethlans-uploads") == []


def test_progress_is_reported_every_8_mib_and_at_the_end(plugin, make, monkeypatch):
    """UP-ZIP-3: ``progress(done, total)`` counts file bytes (the interval lowered here)."""
    monkeypatch.setattr(plugin.core("zip_writer"), "PROGRESS_EVERY", 100)
    calls = []
    make(progress=lambda done, total: calls.append((done, total)))
    assert calls[0][0] >= 100 and calls[-1] == (602, 602) and all(total == 602 for _done, total in calls)


def test_the_self_check_refuses_what_the_worker_would(plugin, make, share, monkeypatch):
    """UP-ZIP-3: a zip the mirror refuses is not published; the text is E7's and the ``.part`` is deleted."""
    module = plugin.core("zip_writer")
    refused = plugin.core("zip_scan").ZipRefused("bad", "x")
    monkeypatch.setattr(module, "scan", lambda zf, limit: (_ for _ in ()).throw(refused))
    with pytest.raises(plugin.core("errors").AddonError, match=r"The zip cannot be used by the farm: bad \(entry 'x'\)\.$"):
        make()
    assert os.listdir(share / "sethlans-uploads") == []


def test_an_existing_part_or_zip_is_never_overwritten(plugin, make, share, flavor):
    """UP-ZIP-3: ``O_EXCL`` on the ``.part``; the publish fails when the zip exists (Windows, and POSIX with hard links)."""
    upload = share / "sethlans-uploads"
    upload.mkdir()
    (upload / (NAME + ".part")).write_bytes(b"other")
    with pytest.raises(FileExistsError):
        make()
    assert (upload / (NAME + ".part")).read_bytes() == b"other"
    (upload / (NAME + ".part")).unlink()
    (upload / NAME).write_bytes(b"existing")
    if not flavor and sys.platform != "win32":
        pytest.skip("rename replaces a file on POSIX; only the descriptor flavor publishes with a link there")
    with pytest.raises(FileExistsError):
        make()
    assert (upload / NAME).read_bytes() == b"existing" and os.listdir(upload) == [NAME]


@pytest.mark.skipif(not hasattr(os, "link") or sys.platform == "win32", reason="POSIX hard links")
def test_a_mount_without_hard_links_publishes_by_rename(plugin, make, share, monkeypatch, flavor):
    """UP-ZIP-3: ``EPERM`` or ``ENOTSUP`` from the link falls back to ``rename``; another error is raised."""
    if not flavor:
        pytest.skip("the descriptor flavor publishes with a link")
    real = os.link

    def refuse(*args, **kwargs):
        raise OSError(errno.EPERM, "no hard links here")

    monkeypatch.setattr(os, "link", refuse)
    written = make()
    assert os.listdir(share / "sethlans-uploads") == [written.file_name]
    monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError(errno.EIO, "disk")))
    with pytest.raises(OSError, match="disk"):
        make(token="beefbeef")
    monkeypatch.setattr(os, "link", real)
    assert os.listdir(share / "sethlans-uploads") == [written.file_name]


def test_missing_folders_are_made_one_level_at_a_time(plugin, make, share):
    """UP-ZIP-3: a missing upload folder (several levels) is made; an existing one is used."""
    written = make(upload="a/b/c")
    assert (share / "a" / "b" / "c" / written.file_name).is_file()
    assert make(upload="a/b/c", token="11111111").file_name != written.file_name


@pytest.mark.parametrize("link_at", ["sethlans-uploads", "up/sub"])
def test_a_link_in_the_upload_path_is_refused_before_any_write(plugin, make, share, tmp_path, link_at):
    """UP-ZIP-3: a link or junction as the upload folder, or as a folder above it, is refused; nothing is written
    to where it points."""
    outside = tmp_path / "outside"
    outside.mkdir()
    first, _, rest = link_at.partition("/")
    if rest:
        (share / first).mkdir()
    dir_link(share / link_at, outside)
    with pytest.raises(plugin.core("errors").AddonError, match="is a link or not a folder"):
        make(upload=link_at + "/deeper" if rest else link_at)
    assert os.listdir(outside) == []


def test_the_share_folder_and_the_upload_name_are_checked(plugin, make, share, tmp_path, flavor):
    """UP-ZIP-3: a file where a folder belongs, a bad upload folder name and a share folder that is not there."""
    (share / "file").write_bytes(b"x")
    with pytest.raises(plugin.core("errors").AddonError, match="not a folder"):
        make(upload="file")
    with pytest.raises(ValueError):
        make(upload="../x")
    with pytest.raises(plugin.core("errors").AddonError, match="share folder cannot be opened"):
        plugin.core("share_target").open_target(str(tmp_path / "gone"), "up", use_fd=flavor)


@pytest.mark.parametrize("stem", ["a/b", r"a\b", "", "CON", "a.", "x~1", "a:b"])
def test_a_stem_that_cannot_be_a_file_name_is_refused_before_the_target_is_opened(plugin, tmp_path, share, stem):
    """UP-ZIP-3 (v1.12): a slash, a backslash or a name the farm refuses; nothing is made on the share."""
    walk = plugin.core("project_walk").walk(str(tmp_path))
    with pytest.raises(plugin.core("errors").AddonError, match="cannot be used in the zip's file name"):
        plugin.core("zip_writer").write(walk, str(share), "sethlans-uploads", stem)
    assert os.listdir(share) == []


def test_a_failing_on_part_leaves_no_part_behind(plugin, make, share):
    """UP-ZIP-3 (v1.12): ``on_part`` runs where the handle is closed again, so its failure removes the ``.part``
    (a Windows share would keep an open one)."""
    def boom(path):
        raise RuntimeError("status file")

    with pytest.raises(RuntimeError, match="status file"):
        make(on_part=boom)
    assert os.listdir(share / "sethlans-uploads") == []


def test_a_file_replaced_by_another_one_after_the_walk_fails_the_send(plugin, make, share, monkeypatch):
    """UP-ZIP-3 (v1.12): the walk's ``st_dev``/``st_ino`` are compared with the opened file; a replacement of the same
    size and time (a swapped link target, a saved-over file) counts as a changed file."""
    module = plugin.core("zip_writer")
    real = module._Pass.copy

    def replace_then_copy(self, zf, entry, info):
        if entry.arcname.endswith("a.txt"):
            data, stamp = open(entry.path, "rb").read(), os.stat(entry.path).st_mtime_ns
            other = entry.path + ".new"
            open(other, "wb").write(data)
            os.utime(other, ns=(stamp, stamp))
            os.replace(other, entry.path)
        return real(self, zf, entry, info)

    monkeypatch.setattr(module._Pass, "copy", replace_then_copy)
    with pytest.raises(plugin.core("errors").AddonError, match="1 files changed while zipping"):
        make()
    assert os.listdir(share / "sethlans-uploads") == []
