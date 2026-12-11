# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/child_proc.py``: ``cancel`` and ``deadline``: terminate once, kill once, never a wait; the wait while a
create may be in flight (5 s after the last ``committing`` seen, the request's limit plus 10 s while it is); the note
of a ``.part`` for the next child; the stop texts (test 17: UP-SND-3, UP-PF-E13)."""
import json

import pytest


def _forced_stop(proc, entry, popen, part=None):
    """Cancel at t=100 and walk the deadline through terminate (105) and kill (110); the child never dies."""
    proc.write_status(entry, seq=2, partial_path=str(part or ""))
    proc.mod.poll(now=1.0)
    proc.mod.cancel(now=100.0)
    proc.mod.deadline(now=104.9)
    assert popen.calls == []
    proc.mod.deadline(now=105.0)
    assert popen.calls == ["terminate"]
    proc.mod.deadline(now=109.9)
    assert popen.calls == ["terminate"]
    proc.mod.deadline(now=110.0)
    proc.mod.deadline(now=200.0)
    return popen.calls


def test_the_editor_never_touches_the_share_it_notes_the_part_for_the_next_child(proc):
    """UP-SND-3 (B1): a child that never dies is terminated once and killed once, and the tick never waits; the ``.part``
    stays on the share and its path goes to ``stale-parts.json``."""
    popen, entry = proc.start()
    part = proc.share_folder / "up" / "Shot-1.zip.part"
    part.write_bytes(b"half")
    assert _forced_stop(proc, entry, popen, part) == ["terminate", "kill"]  # once each, and no wait
    popen.returncode = -9
    assert proc.mod.poll(now=300.0)['state'] == "cancelled"
    assert part.exists()
    [note] = json.loads((proc.store / "stale-parts.json").read_text("utf-8"))
    assert note == {'partial_path': str(part), 'share_folder': str(proc.share_folder), 'upload_folder': "up"}


def test_a_child_that_ends_by_itself_after_a_cancel_leaves_no_note(proc):
    """UP-SND-3: only a forced stop notes a ``.part`` (a child that cancelled itself removed its own)."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=2, partial_path=str(proc.share_folder / "up" / "x.part"))
    proc.mod.poll(now=1.0)
    proc.mod.cancel(now=2.0)
    popen.returncode = 0
    proc.mod.poll(now=3.0)
    assert not (proc.store / "stale-parts.json").exists()


@pytest.mark.parametrize("stage, limit", [("creating", 60), ("asset", 180)])
def test_while_a_create_may_be_in_flight_the_stop_waits_for_its_limit_plus_ten_seconds(proc, stage, limit):
    """UP-SND-3 (M2): a ``committing`` status delays the terminate to the request's limit (60 s, 180 s for the asset
    form) plus 10 s; the kill follows 5 s after the terminate as always."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=2, committing=True, stage=stage)
    proc.mod.poll(now=1.0)
    proc.mod.cancel(now=100.0)
    proc.mod.deadline(now=100.0 + limit + 9.9)
    assert popen.calls == []
    proc.mod.deadline(now=100.0 + limit + 10.0)
    assert popen.calls == ["terminate"]


def test_cancel_writes_to_the_child_once(proc):
    """UP-SND-3 (L1): a second cancel writes nothing more."""
    popen, _entry = proc.start()
    assert proc.mod.cancel(now=1.0) and proc.mod.cancel(now=2.0)
    assert popen.stdin.written.endswith(b"cancel" + bytes([10])) and popen.stdin.written.count(b"cancel" + bytes([10])) == 1


def test_a_commit_that_ends_just_after_the_cancel_is_terminated_five_seconds_after_it_was_last_seen(proc):
    """UP-SND-3 (M1): the terminate is 5 s after the later of the cancel and the last ``committing`` seen, and the
    made-up status of the stopped child keeps the result written with the commit's end."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=2, committing=True)
    proc.mod.poll(now=100.0)
    proc.mod.cancel(now=101.0)
    proc.mod.poll(now=103.0)  # still committing at 103
    proc.write_status(entry, seq=3, committing=False, result={'project': {'id': "x"}})
    proc.mod.poll(now=104.0)
    proc.mod.deadline(now=107.9)
    assert popen.calls == []
    proc.mod.deadline(now=108.0)
    assert popen.calls == ["terminate"]
    popen.returncode = -9
    final = proc.mod.poll(now=109.0)
    assert final['result'] == {'project': {'id': "x"}} and final['state'] == "cancelled"


def test_a_stop_while_redeeming_says_the_code_may_be_used_up(proc):
    """UP-SND-3 (L-d): the redeem stage has its own stop text."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=2, committing=True, stage="redeem")
    proc.mod.poll(now=1.0)
    proc.mod.cancel(now=2.0)
    popen.returncode = -9
    assert proc.mod.poll(now=3.0)['error'] == (
        "Stopped while the manager was redeeming the code; it may be used up. Get a new code on the Connect Unreal "
        "page, and remove this computer there if it is listed.")
