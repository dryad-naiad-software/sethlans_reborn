# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which files go into the zip of the project folder (BA-ZIP-1, BA-ZIP-2, BA-ZIP-3).

``zip_package.select`` runs on a real scratch project folder (``tmp_path``);
the leftovers are what the packing child would report. The writer and the
name rules are in ``test_zip_writer.py``.
"""
import os
import stat
import threading
from types import SimpleNamespace

import pytest

from blender_addon.sethlans.core import zip_collect, zip_package
from blender_addon.sethlans.core.errors import AddonError, Cancelled
from blender_addon.sethlans.core.facts import FileItem
from blender_addon.sethlans.core.paths import path_key

from ._fakes import dir_link, leftover


def _touch(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / "shot"
    folder.mkdir()
    return folder


def _select(project, leftovers, blend="shot.blend", **kwargs):
    return zip_package.select(leftovers, str(project / blend), **kwargs)


def _names(selection):
    return sorted(entry.arcname for entry in selection.entries)


def _reasons(selection, project):
    return {os.path.relpath(item.path, project).replace(os.sep, '/'): item.reason for item in selection.skipped}


class TestWhen:
    @pytest.mark.parametrize('where', ['none', 'outside', 'absolute', 'leaves-the-folder', 'absolute-library'])
    def test_no_leftover_to_zip_sends_the_blend_alone(self, project, where):
        """BA-ZIP-1 / BA-ZIP-2: with no leftover inside the project folder, or only files stored by an absolute
        path (theirs or their library's) or by a // path that climbs above the .blend's folder (the farm could not
        find them in the zip), no zip is made and nothing is handled."""
        outside = _touch(project.parent / "other" / "f_0001.png")
        inside = _touch(project / "seq" / "f_0001.png")
        leftovers = {
            'none': [],
            'outside': [leftover(outside, 'image', "//../other/f_0001.png")],
            'absolute': [leftover(inside, 'image', str(inside))],
            'leaves-the-folder': [leftover(inside, 'image', "//../shot/seq/f_0001.png")],
            'absolute-library': [leftover(inside, 'linked', "//seq/f_0001.png", library=str(project / "l.blend"))],
        }[where]
        selection = _select(project, leftovers)
        assert (selection.use_zip, selection.entries, selection.skipped, selection.handled) == (False, [], [], set())
        assert selection.blend_arcname == "shot.blend"


KIND_CASES = [
    pytest.param("seq/f_0002.png", 'image', 'image', False,
                 ["seq/f_0001.png", "seq/f_0002.png", "seq/f_0010.png", "seq/f_0001_old.png", "seq/g_0001.png",
                  "notes.txt"],
                 ["seq/f_0001.png", "seq/f_0002.png", "seq/f_0010.png"], id='image-sequence-last-digit-run'),
    pytest.param("tex/wood_01.png", 'image', '', False, ["tex/wood_01.png", "tex/wood_02.png"], ["tex/wood_01.png"],
                 id='numbered-single-image-alone'),
    pytest.param("vdb/s_0001.vdb", 'volume', 'frame', False, ["vdb/s_0001.vdb", "vdb/s_0002.vdb", "vdb/s_0001a.vdb"],
                 ["vdb/s_0001.vdb", "vdb/s_0002.vdb"], id='volume-digits-at-extension'),
    pytest.param("abc/c_01x.abc", 'cache', 'frame', False, ["abc/c_01x.abc", "abc/c_02x.abc"], ["abc/c_01x.abc"],
                 id='cache-sequence-digits-not-at-extension'),
    pytest.param("tex/c.<UDIM>.png", 'linked', '', False, ["tex/c.1001.png", "tex/c.1012.png", "tex/c.101.png"],
                 ["tex/c.1001.png", "tex/c.1012.png"], id='udim-token'),
    pytest.param("tex/c.<UVTILE>.png", 'image', '', False, ["tex/c.u1_v1.png", "tex/c.u2_v10.png", "tex/c.1001.png"],
                 ["tex/c.u1_v1.png", "tex/c.u2_v10.png"], id='uvtile-token'),
    pytest.param("clips/take_01.m2ts", 'movie', 'image', False, ["clips/take_01.m2ts", "clips/take_02.m2ts"],
                 ["clips/take_01.m2ts"], id='movie-extension-only-itself'),
    pytest.param("blendcache_shot", 'cache', '', True, ["blendcache_shot/a_000001_00.bphys",
                                                        "blendcache_shot/sub/b.bphys", "blendcache_other/c.bphys"],
                 ["blendcache_shot/a_000001_00.bphys", "blendcache_shot/sub/b.bphys"], id='cache-folder-whole-tree'),
]


class TestContent:
    @pytest.mark.parametrize('name, kind, sequence, tree, on_disk, zipped', KIND_CASES)
    def test_each_leftover_brings_only_its_files(self, project, name, kind, sequence, tree, on_disk, zipped):
        """BA-ZIP-2: a marked image sequence brings the files matching its last digit run, a volume or cache
        sequence a run ending at the extension, a UDIM/UVTILE token four digits or u<n>_v<n>; an unmarked file and
        any of Blender's movie extensions only itself; a cache folder its whole tree; nothing else of the folder.
        The packed copy goes in as the .blend's own name."""
        for disk_name in on_disk:
            _touch(project / disk_name)
        selection = _select(project, [leftover(project / name, kind, "//" + name, sequence=sequence, tree=tree)])
        assert selection.use_zip and selection.skipped == []
        assert _names(selection) == zipped
        assert selection.handled == {path_key(str(project / name))}
        assert selection.blend_arcname == "shot.blend"

    def test_sequence_keeps_the_scenes_spelling_where_case_is_ignored(self, project):
        """BA-ZIP-2: on a file system that ignores letter case, a sequence named 'F_0001.png' in the scene finds
        'f_000n.png' on disk and zips them as the scene spells them, so a farm machine that tells case apart finds
        every frame."""
        for name in ("f_0001.png", "f_0002.png"):
            _touch(project / "seq" / name)
        if not (project / "seq" / "F_0001.png").exists():
            pytest.skip("this file system tells letter case apart")
        selection = _select(project, [leftover(project / "seq" / "F_0001.png", 'image', sequence='image')])
        assert _names(selection) == ["seq/F_0001.png", "seq/F_0002.png"]


class TestLeftOut:
    def test_files_left_out_are_listed_with_their_reason(self, project):
        """BA-ZIP-3 / BA-ZIP-2: a name the manager refuses, a missing file, the project folder itself, a folder that
        is not a cache and anything inside the add-on's user folder are left out with the reason; the rest zipped."""
        _touch(project / "tex" / "ABC~1.png")
        _touch(project / "cache" / "ok.bin")
        _touch(project / "cache" / "user" / "connection.json")
        _touch(project / "plain" / "a.png")
        leftovers = [leftover(project / "tex" / "ABC~1.png", 'image'), leftover(project / "gone" / "x.png", 'image'),
                     leftover(project, 'cache', "//", tree=True), leftover(project / "cache", 'cache', tree=True),
                     leftover(project / "plain", 'image')]
        selection = _select(project, leftovers, user_folder=str(project / "cache" / "user"))
        assert _names(selection) == ["cache/ok.bin"]
        assert _reasons(selection, project) == {
            "tex/ABC~1.png": "a name part that looks like a Windows short name (~1)",
            "gone/x.png": "missing",
            ".": "names the whole project folder",
            "cache/user": "inside the add-on's user folder",
            "plain": "not a regular file",
        }

    def test_a_link_to_the_connection_file_is_never_zipped(self, project, tmp_path):
        """BA-ZIP-3 (security): a hard link to the add-on's connection file inside a cache folder has the token
        file's identity and is refused, whatever its name."""
        user = tmp_path / "user"
        token = _touch(user / "connection.json", b'{"token": "secret"}')
        (project / "cache").mkdir()
        try:
            os.link(token, project / "cache" / "data.bin")
        except OSError as exc:
            pytest.skip(f"no hard links here: {exc}")
        selection = _select(project, [leftover(project / "cache", 'cache', tree=True)], user_folder=str(user))
        assert selection.entries == []
        assert _reasons(selection, project) == {"cache/data.bin": "the add-on's connection file"}

    def test_links_are_listed_and_never_followed(self, project, tmp_path):
        """BA-ZIP-3: a link inside a cache folder, and a link on the way from the project folder to a leftover,
        are listed as 'link'; nothing behind them is zipped."""
        elsewhere = tmp_path / "elsewhere"
        _touch(elsewhere / "f_0001.png")
        _touch(elsewhere / "secret.txt")
        _touch(project / "cache" / "real.bin")
        dir_link(project / "cache" / "jump", elsewhere)
        dir_link(project / "linked", elsewhere)
        selection = _select(project, [leftover(project / "cache", 'cache', tree=True),
                                      leftover(project / "linked" / "f_0001.png", 'image')])
        assert _names(selection) == ["cache/real.bin"]
        assert _reasons(selection, project) == {"cache/jump": "link", "linked/f_0001.png": "link"}

    def test_link_then_dot_dot_is_read_as_written(self, project, tmp_path):
        """BA-ZIP-3 (security): a leftover 'link/../secret.txt' is normalized before any check or open, so it names
        'secret.txt' in the project folder (missing here), never the file beside the link's target."""
        target = tmp_path / "outside" / "deep"
        target.mkdir(parents=True)
        _touch(tmp_path / "outside" / "secret.txt")
        dir_link(project / "link", target)
        raw_path = os.path.join(str(project), "link", os.pardir, "secret.txt")
        selection = _select(project, [leftover(raw_path, 'image', "//link/../secret.txt")])
        assert selection.entries == []
        assert [(item.path, item.reason) for item in selection.skipped] == [(str(project / "secret.txt"), "missing")]

    @pytest.mark.parametrize("tag, is_link", [
        (None, False),  # POSIX: a stat without st_reparse_tag, the file mode alone decides
        (0xA000000C, True),  # symlink
        (0xA0000003, True),  # junction
        (0xA000001D, True),  # LX_SYMLINK
        (0x9000001A, False),  # OneDrive / cloud placeholder: lstat already resolves it, not a link
    ])
    def test_only_name_surrogate_reparse_tags_are_links(self, tag, is_link):
        """BA-ZIP-3 (security): a reparse tag with the name-surrogate bit is never followed; a cloud placeholder is a file."""
        values = {} if tag is None else {'st_reparse_tag': tag}
        assert zip_collect.is_link(SimpleNamespace(st_mode=stat.S_IFREG, **values)) is is_link

    def test_a_blend_name_the_manager_refuses_means_no_zip(self, project):
        """BA-ZIP-3: when the .blend's own name breaks the manager's rules, nothing is zipped and every leftover
        inside the folder is listed with that reason (the packed .blend is sent alone)."""
        _touch(project / "seq" / "f_0001.png")
        selection = _select(project, [leftover(project / "seq" / "f_0001.png", 'image')], blend="SHOT~1.blend")
        assert not selection.use_zip
        assert _reasons(selection, project) == {
            "seq/f_0001.png": "the .blend's own name has a name part that looks like a Windows short name (~1)"}

    @pytest.mark.parametrize('first, second, reason', [
        ("Tex.png", "tex.PNG", zip_collect.DUPLICATE_REASON),
        ("á.png", "á.png", zip_collect.DUPLICATE_REASON),
        ("cache", "cache/x.bin", zip_collect.FILE_AND_FOLDER_REASON),
        ("sub/y.png", "SUB", zip_collect.FILE_AND_FOLDER_REASON),
    ], ids=['letter-case', 'nfd-and-nfc', 'file-then-folder', 'folder-then-file'])
    def test_a_name_the_manager_counts_twice_is_refused(self, project, first, second, reason):
        """BA-ZIP-3 (SC-ZIP-2): a second name equal to the first apart from case or Unicode form, or a name that is
        both a file and a folder, would make the manager refuse the zip; the second one is refused."""
        collector = zip_collect.Collector(str(project), '', 0, None)
        assert collector.claim(first) is None
        assert collector.claim(second) == reason

    def test_in_folder_files_the_zip_does_not_carry_are_listed(self, project):
        """BA-ZIP-2 / BA-PK-1: a file the first check listed inside the folder that the zip does not carry (the
        child's list was cut, say) is "not zipped"; one carried, one outside, one stored absolute are not listed."""
        _touch(project / "seq" / "f_0001.png")
        carried = FileItem(str(project / "seq" / "f_0001.png"), 'image', "image sequence")
        cut = FileItem(str(project / "late" / "g_0001.png"), 'image', "image sequence")
        outside = FileItem(str(project.parent / "x.png"), 'image', "movie")
        absolute = FileItem(str(project / "a.mp4"), 'image', "movie; absolute path")
        selection = _select(project, [leftover(carried.path, 'image', sequence='image')])
        found = zip_package.not_zipped((carried, cut, outside, absolute), str(project / "shot.blend"), selection)
        assert found == [FileItem(cut.path, 'image', "not zipped")]


class TestLimits:
    @pytest.mark.parametrize('limit, value, packed, layout, text', [
        ('MAX_ENTRIES', 2, 0, ["seq/f_0001.png", "seq/f_0002.png"], zip_collect.TOO_MANY_TEXT),
        ('MAX_ENTRIES', 3, 0, ["cache/a/b/x.bin"], zip_collect.TOO_MANY_TEXT),
        ('MAX_BYTES', 10, 5, ["seq/f_0001.png", "seq/f_0002.png"], zip_collect.TOO_LARGE_TEXT),
    ], ids=['entries', 'folders-searched-count', 'bytes'])
    def test_over_a_limit_stops_the_send(self, project, monkeypatch, limit, value, packed, layout, text):
        """BA-ZIP-3: more than 200,000 entries (the packed copy, files left out and folders searched counted) or
        64 GiB (the packed copy's size counted) stops the send with its message; limits lowered here."""
        monkeypatch.setattr(zip_collect, limit, value)
        for name in layout:
            _touch(project / name, b"1234")
        entry = (leftover(project / "cache", 'cache', tree=True) if layout[0].startswith("cache/")
                 else leftover(project / "seq" / "f_0001.png", 'image', sequence='image'))
        with pytest.raises(AddonError) as caught:
            _select(project, [entry], packed_size=packed)
        assert caught.value.text == text

    def test_cancel_stops_the_selection(self, project):
        """BA-UP-1 / BA-ZIP-3: Cancel is checked for every file and folder the selection visits."""
        _touch(project / "cache" / "x.bin")
        cancel = threading.Event()
        cancel.set()
        with pytest.raises(Cancelled):
            _select(project, [leftover(project / "cache", 'cache', tree=True)], cancel_event=cancel)
