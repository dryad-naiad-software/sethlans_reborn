# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The scene reader child's own limits and its start (Blender scenes SC-RD-2):
``RLIMIT_AS`` on POSIX, ``oom_score_adj`` on Linux, both before stdin is
read; ``resource`` is a fake and the ``/proc`` file a temp file. On Windows
the Job's memory limit is checked after the request arrives (security
review M1; the check itself is faked here). Also the ``--read-scene``
launch helpers (``shared.blend_reader.launch``).
"""
import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from shared.blend_reader import child, launch

INFINITY = -1
GIB = 1024 ** 3


class FakeResource:
    RLIMIT_AS = 9
    RLIM_INFINITY = INFINITY

    def __init__(self, hard=INFINITY, error=None):
        self.hard, self.error, self.set = hard, error, []

    def getrlimit(self, which):
        assert which == self.RLIMIT_AS
        return (INFINITY, self.hard)

    def setrlimit(self, which, limits):
        if self.error:
            raise self.error
        self.set.append((which, limits))


@pytest.fixture
def oom_file(tmp_path, monkeypatch):
    path = tmp_path / 'oom_score_adj'
    path.write_text('0')
    monkeypatch.setattr(child, 'OOM_SCORE_ADJ', str(path))
    return path


@pytest.mark.parametrize('system, oom', [('linux', '1000'), ('darwin', '0')], ids=['linux', 'macos'])
def test_posix_sets_2_gib_address_space_and_linux_oom_first(oom_file, system, oom):
    """SC-RD-2: POSIX sets RLIMIT_AS to 2 GiB (soft and hard); Linux also writes oom_score_adj 1000."""
    res = FakeResource()
    assert child.apply_limits(system, res) is None
    assert res.set == [(FakeResource.RLIMIT_AS, (2 * GIB, 2 * GIB))]
    assert oom_file.read_text() == oom


def test_a_lower_hard_limit_is_kept(oom_file):
    """SC-RD-2: a hard limit under 2 GiB cannot be raised; the child takes it instead."""
    res = FakeResource(hard=GIB)
    assert child.apply_limits('linux', res) is None
    assert res.set == [(FakeResource.RLIMIT_AS, (GIB, GIB))]


def test_windows_sets_nothing_in_the_child(oom_file):
    """SC-RD-2: on Windows the parent's Job Object holds the limit; the child sets none."""
    res = FakeResource(error=AssertionError('no rlimit on Windows'))
    assert child.apply_limits('win32', res) is None
    assert oom_file.read_text() == '0'


@pytest.mark.parametrize('system, expected', [('linux', child.ADDRESS_LIMIT_FAILED), ('darwin', None)],
                         ids=['linux', 'macos'])
@pytest.mark.parametrize('error', [ValueError('x'), OSError('x')], ids=['ValueError', 'OSError'])
def test_an_address_limit_that_cannot_be_set(oom_file, system, expected, error):
    """SC-RD-2, M2 (a): Linux refuses to read without RLIMIT_AS; macOS reads on without it (owner, 2026-12-03)."""
    assert child.apply_limits(system, FakeResource(error=error)) == expected


def test_an_oom_score_that_cannot_be_written_is_the_reason(tmp_path, monkeypatch):
    """SC-RD-2: the OOM-first rule is not optional on Linux; a refused write gives the reason."""
    monkeypatch.setattr(child, 'OOM_SCORE_ADJ', str(tmp_path / 'missing' / 'oom_score_adj'))
    assert child.apply_limits('linux', FakeResource()) == child.OOM_FIRST_FAILED


def _main(monkeypatch, reason):
    """``child.main`` with ``apply_limits`` giving ``reason``; (exit code, stdout, stdin left)."""
    stdin, out = io.BytesIO(b'{"path": "x"}'), io.StringIO()
    monkeypatch.setattr(child, 'apply_limits', lambda: reason)
    monkeypatch.setattr(child, 'job_limit_reason', lambda: pytest.fail('the Job was checked'))
    monkeypatch.setattr(child, 'run', lambda *_: pytest.fail('read before the limits were set'))
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=stdin))
    monkeypatch.setattr(sys, 'stdout', out)
    return child.main(exit_now=pytest.fail), out.getvalue(), stdin.read()


def test_a_child_without_its_limits_reads_nothing(monkeypatch):
    """SC-RD-2, SC-RD-10: no limits, no read: exit 2 with only the reason; the request is drained unread."""
    code, out, left = _main(monkeypatch, child.ADDRESS_LIMIT_FAILED)
    assert (code, json.loads(out), left) == (child.EXIT_FAILED, {'error': child.ADDRESS_LIMIT_FAILED}, b'')


@pytest.mark.parametrize('in_force, expected', [(True, None), (False, child.ADDRESS_LIMIT_FAILED)],
                         ids=['held', 'missing'])
def test_windows_needs_the_jobs_memory_limit(in_force, expected):
    """M1: on Windows the child reads only inside a Job whose memory limit is JOB_MEMORY_LIMIT or less."""
    asked = []
    assert child.job_limit_reason('win32', lambda limit: asked.append(limit) or in_force) == expected
    assert asked == [child.JOB_MEMORY_LIMIT]


def test_other_systems_have_no_job_check():
    """M1: only Windows checks a Job; POSIX limits are set by the child itself."""
    assert child.job_limit_reason('linux', lambda _limit: pytest.fail('asked')) is None


class _Stdin(io.BytesIO):
    """Records when the request was read."""
    read_done = False

    def read(self, *args):
        data = super().read(*args)
        self.read_done = True
        return data


def test_windows_checks_the_job_after_the_request_and_refuses_without_it(monkeypatch):
    """M1: the parent assigns the Job before it writes, so the check runs after the read; no limit, exit 2, no read."""
    stdin, out = _Stdin(b'{"path": "x"}'), io.StringIO()

    def no_limit():
        assert stdin.read_done, 'the Job was checked before the request arrived'
        return child.ADDRESS_LIMIT_FAILED

    monkeypatch.setattr(child, 'apply_limits', lambda: None)
    monkeypatch.setattr(child, 'job_limit_reason', no_limit)
    monkeypatch.setattr(child, 'run', lambda *_: pytest.fail('read without the Job limit'))
    monkeypatch.setattr(sys, 'stdin', SimpleNamespace(buffer=stdin))
    monkeypatch.setattr(sys, 'stdout', out)
    assert child.main(exit_now=pytest.fail) == child.EXIT_FAILED
    assert json.loads(out.getvalue()) == {'error': child.ADDRESS_LIMIT_FAILED}


def test_child_argv_runs_the_manager_with_the_flag(monkeypatch):
    """SC-RD-2: from source the child is run_manager.py under this interpreter; frozen, the manager exe itself."""
    argv = launch.child_argv()
    assert argv[0] == sys.executable and argv[-1] == launch.READ_SCENE_FLAG
    assert Path(argv[1]).name == 'run_manager.py' and Path(argv[1]).is_file()
    monkeypatch.setattr(launch, 'is_frozen', lambda: True)
    assert launch.child_argv() == [sys.executable, launch.READ_SCENE_FLAG]


def test_read_scene_with_other_arguments_is_refused(monkeypatch):
    """SC-RD-2: the child flag takes no other argument; a mix exits 1 and runs no read."""
    monkeypatch.setattr(child, 'main', lambda: pytest.fail('the child ran'))
    with pytest.raises(SystemExit) as stop:
        launch.dispatch([launch.READ_SCENE_FLAG, '--setup'])
    assert stop.value.code == launch.EXIT_USAGE
