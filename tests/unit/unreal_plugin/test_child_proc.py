# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``core/child_proc.py``: the editor's side of the background process: start, the registry, ``poll``, the engine
Python and the final statuses it makes up (test 17: UP-SND-1 to -3; UP-PF-E13)."""
import gc
import json
import os
import subprocess
import sys

import pytest

from tests.unit.unreal_plugin._child_fakes import FakePopen


def test_start_runs_the_engine_python_isolated_with_the_request_on_stdin(proc, plugin):
    """UP-SND-1: ``[python, -I, child_main.py, work]``, no shell, a pipe for stdin, no console window on Windows, the
    request as the first line, stdin left open, the work folder under ``outbox``, the log in it."""
    popen, entry = proc.start()
    assert popen.argv[:2] == [sys.executable, "-I"] and popen.argv[3] == entry.work
    assert popen.argv[2] == os.path.join(plugin.root, "sethlans_unreal", "core", "child_main.py")
    assert popen.kwargs['shell'] is False and popen.kwargs['stdin'] == subprocess.PIPE
    assert popen.kwargs['stderr'] == subprocess.STDOUT
    assert popen.kwargs['creationflags'] == (getattr(subprocess, 'CREATE_NO_WINDOW', 0) if os.name == 'nt' else 0)
    assert json.loads(popen.stdin.written)['action'] == "send" and popen.stdin.written.endswith(b"\n")
    assert not popen.stdin.closed
    parent, name = os.path.split(entry.work)
    assert parent == os.path.join(str(proc.store), "outbox") and len(name) == 32
    assert os.path.exists(os.path.join(entry.work, "child.log"))


def test_only_one_action_runs_at_a_time(proc, plugin):
    """UP-SND-1, UP-PF-E13: a second start is refused with the "already running" text; the first keeps running."""
    popen, _entry = proc.start()
    with pytest.raises(proc.mod.ChildError, match="A send is already running."):
        proc.start()
    assert proc.mod.is_running() and len(FakePopen.made) == 1 and not popen.stdin.closed


def test_dropping_every_reference_does_not_cancel(proc):
    """UP-SND-1, UP-SND-3: the registry keeps the ``Popen``: a collected dialog object never closes the child's stdin."""
    popen, entry = proc.start()
    del entry
    gc.collect()
    assert proc.mod.is_running() and not popen.stdin.closed


@pytest.mark.parametrize("system, parts", [("win32", ("python.exe",)), ("linux", ("bin", "python3")),
                                           ("darwin", ("bin", "python3"))])
def test_the_engine_python_is_found_from_the_base_prefix(proc, tmp_path, system, parts):
    """UP-SND-1: Windows ``<prefix>/python.exe``, else ``<prefix>/bin/python3``; a missing file names its path."""
    prefix = tmp_path / "py"
    with pytest.raises(proc.mod.ChildError, match="Unreal's own Python was not found at"):
        proc.mod.engine_python(str(prefix), system)
    target = prefix.joinpath(*parts)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"")
    assert proc.mod.engine_python(str(prefix), system) == str(target)


def test_poll_returns_only_new_statuses_and_at_most_every_quarter_second(proc):
    """UP-SND-2: a read at most every 0.25 s; a status already returned is not returned again."""
    popen, entry = proc.start()
    assert proc.mod.poll(now=10.0) is None
    proc.write_status(entry, seq=1, text="a")
    assert proc.mod.poll(now=10.1) is None
    assert proc.mod.poll(now=10.3)['text'] == "a"
    assert proc.mod.poll(now=10.6) is None
    proc.write_status(entry, seq=2, text="b")
    assert proc.mod.poll(now=10.7) is None and proc.mod.poll(now=10.9)['text'] == "b"
    assert popen.returncode is None and proc.mod.is_running()


@pytest.mark.parametrize("content", ["{\"seq\": 1, \"state\": \"runni", "[]", "{\"seq\": 1, \"state\": \"gone\"}",
                                     "{\"seq\": \"1\", \"state\": \"running\"}", "x" * (1024 * 1024 + 1)],
                         ids=["half written", "not an object", "unknown state", "seq not a number", "over 1 MiB"])
def test_a_bad_or_oversize_status_file_is_ignored(proc, content):
    """UP-SND-2: a half-written file, a wrong shape or a file over 1 MiB gives no status (and no error)."""
    _popen, entry = proc.start()
    with open(os.path.join(entry.work, "status.json"), "w", encoding="utf-8") as handle:
        handle.write(content)
    assert proc.mod.poll(now=1.0) is None


def test_the_final_status_comes_after_the_exit_and_removes_the_entry_and_the_folder(proc):
    """UP-SND-2: a ``done`` status read while the process lives is not the end; after the exit it is returned once,
    the registry is empty and the work folder gone."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=4, state="done", result={'k': 1})
    assert proc.mod.poll(now=1.0)['state'] == "done" and proc.mod.is_running()
    popen.returncode = 0
    final = proc.mod.poll(now=1.1)
    assert (final['seq'], final['state'], final['result']) == (4, "done", {'k': 1})
    assert not proc.mod.is_running() and not os.path.exists(entry.work) and proc.mod.poll(now=2.0) is None


def test_a_child_that_died_without_a_final_status_is_a_failed_send(proc):
    """UP-SND-2: no status or a ``running`` one at exit: ``failed`` with a fixed text; the partial result is kept."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=3, result={'project': {'id': "x"}}, partial_path="p.part")
    proc.mod.poll(now=1.0)
    popen.returncode = 1
    final = proc.mod.poll(now=2.0)
    assert (final['state'], final['result'], final['partial_path']) == ("failed", {'project': {'id': "x"}}, "p.part")
    assert final['seq'] == 4 and "ended before it finished" in final['error']


def test_a_cancelled_child_that_was_stopped_ends_cancelled(proc):
    """UP-SND-3: after ``cancel`` a child that exits with no final status is reported ``cancelled``."""
    popen, _entry = proc.start()
    assert proc.mod.cancel(now=1.0) and popen.stdin.written.endswith(b"cancel\n")
    popen.returncode = 1
    assert proc.mod.poll(now=2.0)['state'] == "cancelled"


def test_a_stop_during_a_create_says_the_record_may_exist(proc):
    """UP-SND-3 (M2): the made-up status after a stop while ``committing`` is the spec's text."""
    popen, entry = proc.start()
    proc.write_status(entry, seq=2, committing=True)
    proc.mod.poll(now=1.0)
    proc.mod.cancel(now=2.0)
    popen.returncode = -9
    final = proc.mod.poll(now=3.0)
    assert final['error'] == ("Stopped while the manager was creating a record; it may exist. "
                              "Check the project page before sending again.")


def test_a_child_that_exits_zero_without_a_final_status_says_to_check_the_project_page(proc):
    """UP-SND-2 (M1): exit code 0 and no final status: the made-up text asks for a look at the project page."""
    popen, _entry = proc.start()
    popen.returncode = 0
    final = proc.mod.poll(now=1.0)
    assert (final['state'], final['error']) == ("failed", "The send finished but its result could not be read. "
                                                          "Check the project page before sending again.")


def test_a_failed_start_kills_the_child_and_waits_for_it(proc, plugin):
    """UP-SND-1 (L8): when the request cannot be written the child is killed and waited for, then the error is raised."""
    class Broken(FakePopen):
        def __init__(self, argv, **kwargs):
            super().__init__(argv, **kwargs)
            self.stdin.write = self._refuse

        @staticmethod
        def _refuse(data):
            raise BrokenPipeError()

    FakePopen.made = []
    request = {'action': "send", 'project_dir': str(proc.share_folder), 'store_folder': str(proc.store), 'values': {}}
    with pytest.raises(proc.mod.ChildError, match="could not be started"):
        proc.mod.start(request, str(plugin.root), str(proc.store), python=sys.executable, popen=Broken)
    assert FakePopen.made[0].calls == ["kill", "wait"] and not proc.mod.is_running()
    assert os.listdir(proc.store / "outbox") == []
