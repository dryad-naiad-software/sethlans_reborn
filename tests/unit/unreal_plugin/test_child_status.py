# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/child_status.py``: the status file (atomic, rate-limited, the final write, an unserialisable result) and the
context's commit flag and its end with the result so far (test 17: UP-SND-2, UP-SND-3); the code's redaction forms."""
import os

import pytest

from tests.unit.unreal_plugin._child_fakes import Clock, status_of


def test_the_status_is_written_whole_and_at_most_every_two_tenths_of_a_second(plugin, tmp_path):
    """UP-SND-2: atomic replace (no temporary file left), rate-limited, the final write always made, ``seq`` up from 1."""
    clock, tmp_path = Clock(), tmp_path / "w"
    tmp_path.mkdir()
    writer = plugin.core("child_status").StatusWriter(str(tmp_path), clock)
    writer.update(stage="zipping", text="a")
    assert status_of(tmp_path)['seq'] == 1
    clock.now += 0.1
    writer.update(text="b")
    assert status_of(tmp_path)['text'] == "a"
    clock.now += 0.11
    writer.update(text="c", done_bytes=5)
    assert (status_of(tmp_path)['seq'], status_of(tmp_path)['text'], status_of(tmp_path)['done_bytes']) == (2, "c", 5)
    writer.update(text="d")
    writer.final("done", result={'ok': 1})
    final = status_of(tmp_path)
    assert (final['seq'], final['state'], final['text'], final['result']) == (3, "done", "d", {'ok': 1})
    assert sorted(os.listdir(tmp_path)) == ["status.json"]


def test_a_stage_change_is_written_at_once_but_progress_is_rate_limited(plugin, tmp_path):
    """UP-SND-2 (L3): a stage change is written in one try whatever the clock; progress keeps the 0.2 s limit."""
    clock, work = Clock(), tmp_path / "w4"
    work.mkdir()
    child_status = plugin.core("child_status")
    ctx = child_status.Context(child_status.StatusWriter(str(work), clock), "p", "s")
    ctx.stage("zipping", "a")
    ctx.stage("hashing", "b")
    assert (status_of(work)['stage'], status_of(work)['seq']) == ("hashing", 2)
    ctx.progress("hashing", "c", 1, 9)
    assert status_of(work)['seq'] == 2
    clock.now += 0.25
    ctx.progress("hashing", "c", 2, 9)
    assert (status_of(work)['seq'], status_of(work)['done_bytes']) == (3, 2)


def test_a_commit_is_flagged_in_the_status_and_a_cancel_during_it_says_so(plugin, tmp_path):
    """UP-SND-3 (M2): ``committing`` is true while a create that cannot be aborted runs and false after; a cancel
    during it changes the status line to the waiting text."""
    work = tmp_path / "w5"
    work.mkdir()
    child_status = plugin.core("child_status")
    ctx = child_status.Context(child_status.StatusWriter(str(work)), "p", "s")
    inside = []

    def create():
        inside.append(status_of(work)['committing'])
        ctx.cancel()
        inside.append(status_of(work)['text'])
        return 7

    assert ctx.committed(create)() == 7
    assert inside == [True, "Cancelling after the manager answers" + chr(8230)] and status_of(work)['committing'] is False


def test_a_result_that_cannot_be_serialised_ends_as_a_minimal_failed_status(plugin, tmp_path):
    """UP-SND-2 (M1): the final write falls back to ``{seq, state: failed, error}``."""
    work = tmp_path / "w6"
    work.mkdir()
    writer = plugin.core("child_status").StatusWriter(str(work))
    writer.final("done", result={'bad': object()})
    assert status_of(work) == {'seq': 1, 'state': "failed", 'error': "The result could not be written."}


def test_the_pairing_code_is_redacted_in_every_form(plugin):
    """Security: as typed, plain and ``XXXX-XXXX``."""
    assert plugin.core("child_main").code_forms("abcd 2345") == ["abcd 2345", "ABCD2345", "ABCD-2345"]
    assert plugin.core("child_main").code_forms("short") == []  # a text that is no code is not blanked out


def test_the_end_of_a_commit_carries_the_result_so_far(plugin, tmp_path):
    """UP-SND-3 (M1): ``committing: false`` is written together with the result made until then."""
    work = tmp_path / "w7"
    work.mkdir()
    child_status = plugin.core("child_status")
    ctx = child_status.Context(child_status.StatusWriter(str(work)), "p", "s")

    def create():
        ctx.result['project'] = {'id': "x"}

    ctx.committed(create)()
    assert (status_of(work)['committing'], status_of(work)['result']) == (False, {'project': {'id': "x"}})


def test_a_commit_does_not_start_after_a_cancel(plugin, tmp_path):
    """UP-SND-3 (L-a): cancel is checked before ``committing`` is written, so a name retry after a cancel is not sent."""
    work = tmp_path / "w8"
    work.mkdir()
    child_status = plugin.core("child_status")
    ctx = child_status.Context(child_status.StatusWriter(str(work)), "p", "s")
    sent = []
    ctx.cancel()
    with pytest.raises(plugin.core("errors").Cancelled):
        ctx.committed(lambda: sent.append(1))()
    assert sent == [] and ctx.writer.status['committing'] is False
