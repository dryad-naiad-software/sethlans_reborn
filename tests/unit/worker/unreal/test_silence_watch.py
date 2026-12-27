# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""One silence of a render: when the system log is read, once, and what ends the silence (#756 UL-HANG-1, 2)."""
import os

import pytest

from sethlans_worker_agent.unreal_executor.silence_watch import CHECK_SECONDS, SilenceWatch, for_launch, is_progress

HANG = 900.0
STOPPED = "The graphics card stopped answering (driver report: Xid 109)."
BUSY, IDLE = False, True


class FakeReader:

    def __init__(self, *answers):
        self.answers, self.looks = list(answers), []

    def fault(self, pids, since):
        self.looks.append((pids, since))
        return self.answers.pop(0)


def test_a_fault_ends_a_busy_render_after_the_whole_silence():
    reader = FakeReader('Xid 109')
    watch = SilenceWatch(HANG, 0.0, reader)
    assert watch.check(999.0, 100.0, BUSY, {5}) == ''
    assert watch.check(1000.0, 100.0, None, {5}) == ''  # busy or idle is not known yet
    assert reader.looks == []
    assert watch.check(1000.0, 100.0, BUSY, {5}) == STOPPED
    assert reader.looks == [({5}, 100.0)]


def test_the_log_is_read_once_per_silence_and_a_new_line_starts_another():
    reader = FakeReader('', 'Xid 109')
    watch = SilenceWatch(HANG, 0.0, reader)
    assert [watch.check(now, 100.0, BUSY, ()) for now in (1000.0, 1002.0, 5000.0)] == ['', '', '']
    assert len(reader.looks) == 1
    assert watch.check(5899.0, 5000.0, BUSY, ()) == ''
    assert watch.check(5900.0, 5000.0, BUSY, ()) == STOPPED


def test_a_new_output_file_ends_the_silence(tmp_path):
    reader = FakeReader('')
    watch = SilenceWatch(HANG, 0.0, reader, tmp_path)
    watch.check(0.0, 0.0, None, ())
    (tmp_path / 'frame.0001.png').write_bytes(b'x')
    (tmp_path / 'folder').mkdir()
    watch.check(500.0, 0.0, None, ())
    assert watch.check(900.0, 0.0, BUSY, ()) == '' and reader.looks == []
    watch.check(900.0 + CHECK_SECONDS, 0.0, BUSY, ())  # the same file again is nothing new
    watch.check(1400.0, 0.0, BUSY, ())
    assert reader.looks == [((), 500.0)]


def test_a_missing_output_folder_is_silence_and_an_unlistable_one_is_not(tmp_path, monkeypatch):
    watch = SilenceWatch(HANG, 0.0, FakeReader('Xid 109'), tmp_path / 'later')

    def refused(_path):
        raise PermissionError('no')

    with monkeypatch.context() as patched:
        patched.setattr(os, 'scandir', refused)
        assert watch.check(900.0, 0.0, BUSY, ()) == ''
    assert watch.check(1800.0, 0.0, BUSY, ()) == STOPPED


@pytest.mark.parametrize('answer, words', [('GPU reset', STOPPED.replace('Xid 109', 'GPU reset')), ('', '')])
def test_an_idle_render_has_the_log_read_once_more_for_the_reason(answer, words):
    reader = FakeReader('', answer)
    watch = SilenceWatch(HANG, 0.0, reader)
    watch.check(900.0, 0.0, BUSY, ())
    assert watch.check(902.0, 0.0, IDLE, {5}) == words
    assert reader.looks[1] == ({5}, 0.0)


@pytest.mark.parametrize('command, card_key, watched', [
    (('journalctl',), 'pci:0000:03:00.0', True),
    ((), 'pci:0000:03:00.0', False),              # a system without a kernel log command: no folder is listed either
    (('journalctl',), None, False),               # a start without a card
    (('journalctl',), 'apple-gpu', False),
])
def test_a_watch_is_made_only_where_a_kernel_log_can_say_something(command, card_key, watched):
    watch = for_launch(command, {}, card_key, 0.0, HANG, lambda: False)
    assert (watch is not None) is watched


@pytest.mark.parametrize('line, progress', [
    ("[2026.01.02-03.04.05:678][ 12]LogCore: Warning: Unable to statfs('/x/Saved'): errno=2 (No such file)", False),
    ("LogCore: Warning: Unable to statfs('/x'): errno=2 (No such file)", False),
    ("[2026.01.02-03.04.05:678][ 12]LogMovieRenderPipeline: Rendering frame 12", True),
    ("LogPython: LogCore: Warning: Unable to statfs('/x')", True),
])
def test_the_line_a_stuck_unreal_repeats_is_no_progress(line, progress):
    assert is_progress(line) is progress
