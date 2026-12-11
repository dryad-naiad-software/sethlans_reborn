# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The packing child, parent side: report, copy, exit code, time limit (BA-PK-1, PF-E11, PF-E12).
"""
import json
import os
import subprocess
import threading
import time

import pytest

from blender_addon.sethlans.core import pack_child, preflight
from blender_addon.sethlans.core.errors import AddonError, PackError

from ._fakes import FakePopen, dir_link, good_report, leftover, private_folder, scene_facts, send_plan

LEFT = leftover("/projects/shot/seq/f_0001.png", "image", "//seq/f_0001.png", sequence="image")
SCHEMA_KEYS = "Packing failed: the report's keys are wrong"
SCHEMA_TEXT = "Packing failed: the report's 'blender' or 'scene' is not a short text"
SCHEMA_LEFT = "Packing failed: the report's 'leftover' is not a list of path and kind entries"


def _report_file(tmp_path, data):
    path = tmp_path / "report.json"
    path.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode("utf-8"))
    return path


class TestReport:
    def test_good_report_is_accepted(self, tmp_path):
        """BA-PK-1: a JSON object with exactly the six keys, right types and caps is the report."""
        report = good_report(leftover=[LEFT] * 500, pack_errors=["x" * 1024])
        assert pack_child.read_report(_report_file(tmp_path, report)) == report

    @pytest.mark.parametrize('data, text', [
        (good_report(extra=1), SCHEMA_KEYS),
        ({k: v for k, v in good_report().items() if k != 'scene'}, SCHEMA_KEYS),
        (good_report(scene=5), SCHEMA_TEXT),
        (good_report(leftover=[dict(LEFT, path=1)]), SCHEMA_LEFT),
        (good_report(leftover=[LEFT] * 501), SCHEMA_LEFT),
        (good_report(leftover=[dict(LEFT, path="x" * 1025)]), SCHEMA_LEFT),
        (good_report(leftover=[dict(LEFT, sequence=["image"])]), SCHEMA_LEFT),
        (good_report(leftover=[dict(LEFT, sequence="frames")]), SCHEMA_LEFT),
        (good_report(leftover=[dict(LEFT, tree=1)]), SCHEMA_LEFT),
        (good_report(leftover=[{"path": "/p/a.png", "kind": "image"}]), SCHEMA_LEFT),
        (good_report(truncated="no"), "Packing failed: the report's 'truncated' is not true or false"),
        (b"{not json", "Packing failed: the report is not JSON"),
        (b"[" * 1000000 + b"]" * 1000000, "Packing failed: the report is not JSON"),
        (None, "Packing failed: Blender wrote no report."),
    ], ids=['unknown-key', 'missing-scene', 'wrong-type', 'wrong-entry-type', 'too-many-entries', 'string-too-long',
            'sequence-not-text', 'unknown-sequence-rule', 'tree-not-bool', 'entry-without-new-keys',
            'truncated-not-bool', 'not-json', 'nested-too-deep', 'no-report'])
    def test_bad_report_fails_with_its_message(self, tmp_path, data, text):
        """BA-PK-1 / BA-ZIP-2: anything but the exact schema (keys, types, the leftover's sequence rule and tree flag,
        truncated, 500 entries, 1024 characters) is "Packing failed"."""
        path = tmp_path / "report.json" if data is None else _report_file(tmp_path, data)
        with pytest.raises(PackError) as caught:
            pack_child.read_report(path)
        assert caught.value.text == text


class TestOutput:
    @pytest.mark.parametrize('magic', [b"BLENDER-v405", b"\x1f\x8b\x08\x00", b"\x28\xb5\x2f\xfd"],
                             ids=['plain', 'gzip', 'zstd'])
    def test_blend_magic_is_accepted(self, tmp_path, magic):
        """BA-PK-1: the copy starts with a .blend magic (BLENDER, gzip, zstd); its size is returned."""
        copy = tmp_path / "packed.blend"
        copy.write_bytes(magic + bytes(10))
        assert pack_child.check_output(copy) == len(magic) + 10

    @pytest.mark.parametrize('content, text', [
        (None, "Packing failed: Blender wrote no packed copy."),
        (b"", "Packing failed: the packed copy is not a .blend file"),
        (b"PK\x03\x04zip", "Packing failed: the packed copy is not a .blend file"),
    ], ids=['missing', 'empty', 'not-blend'])
    def test_missing_or_foreign_copy_fails(self, tmp_path, content, text):
        """BA-PK-1: a missing, empty or non-.blend copy is "Packing failed"."""
        copy = tmp_path / "packed.blend"
        if content is not None:
            copy.write_bytes(content)
        with pytest.raises(PackError) as caught:
            pack_child.check_output(copy)
        assert caught.value.text == text

    @pytest.mark.parametrize('code, first_line', [
        (1, "Packing failed: Blender exited with code 1."),
        (3, "Packing failed: the packing script failed."),
    ], ids=['blender-exit', 'script-exception'])
    def test_non_zero_exit_shows_the_last_20_clean_log_lines(self, tmp_path, code, first_line):
        """BA-PK-1: a non-zero exit fails with the log's last 20 lines, cleaned by the BA-NET-8 text rule."""
        log = tmp_path / "pack.log"
        log.write_bytes("".join(f"line {i}‮\x07\n" for i in range(1, 26)).encode("utf-8"))
        text = pack_child.exit_failure(code, log).text
        assert text.split("\n") == [first_line] + [f"line {i}" for i in range(6, 26)]


class TestRunChild:
    def test_timeout_kills_the_child(self, tmp_path):
        """BA-PK-1: after 15 minutes (injected clock) the child is killed with its message; output goes to the
        log file, no shell, never an undrained pipe."""
        popen = FakePopen(on_wait=lambda proc: None)  # never ends by itself
        clock = iter([0.0, 900.0, 900.5]).__next__  # start, at the limit, past it
        log = tmp_path / "pack.log"
        with pytest.raises(AddonError) as caught:
            pack_child.run_child(["blender"], log, threading.Event(), clock=clock, popen=popen)
        assert caught.value.text == "Packing took longer than 15 minutes."
        [proc] = popen.procs
        assert proc.killed and proc.waits == 3  # two polls, then the wait after the kill
        kwargs = proc.kwargs
        assert kwargs['shell'] is False and kwargs['stderr'] == subprocess.STDOUT
        assert kwargs['stdin'] == subprocess.DEVNULL and str(kwargs['stdout'].name) == str(log)


class TestPackFindings:
    def test_other_saved_scene_is_pf_e11(self):
        """PF-E11: the report's scene differs from the panel's scene."""
        found = preflight.pack_findings(good_report(scene="Layout"), 1024, scene_facts(), send_plan(scene_name="Scene"))
        assert [(f.code, f.level, f.text) for f in found] == [(
            'PF-E11', 'error',
            "The saved file renders scene 'Layout', but this panel shows 'Scene'. Switch to 'Scene' and save, "
            "or switch back.")]

    def test_refused_path_is_pf_e12(self):
        """PF-E12: a non-empty 'refused' blocks the send with its text and lists the path."""
        refused = "/home/artist/extensions/.user/user_default/sethlans/connection.json"
        found = preflight.pack_findings(good_report(refused=[refused]), None, scene_facts(), send_plan())
        assert [(f.code, f.level, f.text) for f in found] == [
            ('PF-E12', 'error', "The scene references a Sethlans connection file; it was not sent.")]
        assert [item.path for item in found[0].items] == [refused]


HEX = "0123456789abcdef" * 2


class TestOutbox:
    """BA-PK-1 work folders: ``<user folder>/outbox/<uuid4 hex>/``, old ones removed at register."""

    def test_only_old_real_hex_folders_are_removed(self, user_folder):
        """BA-PK-1: real 32-hex folders older than the age go; fresh ones, other names and files stay."""
        outbox = private_folder(user_folder / "outbox")
        now = time.time() + 7200
        for name in (HEX, "f" * 32, "not-a-workdir", "a" * 31):
            private_folder(outbox / name)
        (outbox / ("b" * 32)).write_bytes(b"x")
        os.utime(outbox / ("f" * 32), (now, now))
        assert pack_child.clean_outbox(user_folder, now=now) == 1
        assert sorted(os.listdir(outbox)) == sorted(["f" * 32, "not-a-workdir", "a" * 31, "b" * 32])

    @pytest.mark.parametrize('setup', ['outbox-link', 'workdir-link', 'outside-home'])
    def test_links_and_foreign_folders_are_never_cleaned(self, client_home, user_folder, tmp_path, setup):
        """BA-PK-1 / BA-NET-6: a linked outbox or a linked work folder is never followed (its target's folders
        survive) and a linked outbox refuses new work folders; a user folder outside the home is left alone."""
        victim = private_folder(tmp_path / "victim" / HEX)
        (victim / "keep.txt").write_text("keep", encoding="utf-8")
        folder = user_folder
        if setup == 'outbox-link':
            dir_link(user_folder / "outbox", victim.parent)
        elif setup == 'workdir-link':
            dir_link(private_folder(user_folder / "outbox") / ("e" * 32), victim)
        else:
            folder = victim.parent.parent
            os.rename(victim.parent, folder / "outbox")
            victim = folder / "outbox" / HEX
        assert pack_child.clean_outbox(folder, now=time.time() + 7200) == 0
        assert (victim / "keep.txt").read_text(encoding="utf-8") == "keep"
        if setup != 'workdir-link':
            with pytest.raises(AddonError):
                pack_child.make_workdir(folder)
