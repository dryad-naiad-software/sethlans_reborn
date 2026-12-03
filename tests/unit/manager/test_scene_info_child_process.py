# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The operating-system side of the scene reader's child (Blender scenes
SC-RD-2, test 6): the whole process tree is measured and killed, then
waited for; the Windows Job Object is required. psutil and ``win_job``
are replaced; no process starts.
"""
import sys
from types import SimpleNamespace

import psutil
import pytest

from workers.services.scene_info import child_process


class Member:
    def __init__(self, pid, rss, children=()):
        self.pid, self._rss, self._children, self.killed = pid, rss, list(children), False

    def children(self, recursive=False):
        return list(self._children)

    def memory_info(self):
        return SimpleNamespace(rss=self._rss)

    def kill(self):
        self.killed = True


class Popen:
    pid = 10

    def __init__(self):
        self.killed = self.waited = False

    def kill(self):
        self.killed = True

    def wait(self, timeout=None):
        self.waited = timeout
        return -9


@pytest.fixture
def tree(monkeypatch):
    """A venv launcher (pid 10) running the real interpreter (pid 11)."""
    inner = Member(11, 900 * 1024 ** 2)
    outer = Member(10, 200 * 1024 ** 2, [inner])
    monkeypatch.setattr(child_process.psutil, 'Process', lambda pid: outer if pid == 10 else None)
    return outer, inner


def test_resident_memory_adds_up_the_whole_tree(tree):
    """SC-RD-2 backstop: the launcher and its interpreter count together (over 1 GiB here)."""
    assert child_process.resident_bytes(Popen()) == 1100 * 1024 ** 2 > child_process.MEMORY_LIMIT


def test_kill_tree_kills_every_member_then_waits_5_s(tree, monkeypatch):
    """SC-RD-2: kill the child and its children, ``psutil.wait_procs`` with 5 s, then reap the child."""
    waited = {}
    monkeypatch.setattr(child_process.psutil, 'wait_procs',
                        lambda members, timeout: waited.update(members=members, timeout=timeout))
    proc = Popen()
    child_process.kill_tree(proc)
    assert all(member.killed for member in tree)
    assert waited == {'members': list(tree), 'timeout': 5.0}
    assert proc.waited == 5.0


def test_a_gone_child_measures_zero(monkeypatch):
    def gone(pid):
        raise psutil.NoSuchProcess(pid)
    monkeypatch.setattr(child_process.psutil, 'Process', gone)
    assert child_process.resident_bytes(Popen()) == 0


@pytest.mark.skipif(sys.platform != 'win32', reason='the Job Object is Windows only')
@pytest.mark.parametrize('job, assigned, made, used', [
    (7, True, (7, True), True), (None, True, (None, False), False), (7, False, (7, True), False),
], ids=['limited', 'no job', 'not assigned'])
def test_windows_needs_the_job_object(monkeypatch, job, assigned, made, used):
    """SC-RD-2, security M1, C23-6: a 1 GiB Job is made first; the suspended child is put in it, then
    resumed; a child that is not in it is never resumed and not used."""
    from shared import win_job
    from shared.blend_reader.limits import JOB_MEMORY_LIMIT
    events = []
    monkeypatch.setattr(win_job, 'create_job', lambda process_memory_limit: events.append(
        ('create', process_memory_limit)) or job)
    monkeypatch.setattr(win_job, 'assign_process', lambda j, proc: events.append(('assign', proc.pid)) or assigned)
    monkeypatch.setattr(child_process.psutil, 'Process',
                        lambda pid: SimpleNamespace(resume=lambda: events.append(('resume', pid))))
    assert child_process.MEMORY_LIMIT == JOB_MEMORY_LIMIT == 1024 ** 3
    assert child_process.make_job() == made
    assert child_process.assign_job(made[0], Popen()) is used
    expected = [('create', 1024 ** 3)] + ([('assign', 10)] if job is not None else []) + (
        [('resume', 10)] if used else [])
    assert events == expected


@pytest.mark.skipif(sys.platform != 'win32', reason='the Job Object is Windows only')
def test_a_child_that_cannot_be_resumed_is_not_used(monkeypatch):
    """C23-6: assigned but not resumed means not used (the caller kills it)."""
    from shared import win_job

    def no_resume(pid):
        raise psutil.AccessDenied(pid)
    monkeypatch.setattr(win_job, 'assign_process', lambda j, proc: True)
    monkeypatch.setattr(child_process.psutil, 'Process', no_resume)
    assert child_process.assign_job(7, Popen()) is False


@pytest.mark.skipif(sys.platform != 'win32', reason='CREATE_SUSPENDED is Windows only')
def test_the_windows_child_starts_suspended_and_windowless(monkeypatch):
    """C23-6: ``CREATE_SUSPENDED`` (0x4) so nothing runs before the Job holds the child."""
    seen = {}
    monkeypatch.setattr(child_process.subprocess, 'Popen', lambda argv, **kwargs: seen.update(kwargs) or 'proc')
    child_process.spawn(['child'])
    assert seen['creationflags'] == 0x4 | 0x08000000


@pytest.mark.skipif(sys.platform != 'win32', reason='the Job Object is Windows only')
def test_a_job_api_error_means_not_limited(monkeypatch):
    """Security M1: any failure making or filling the Job means the child is not used."""
    from shared import win_job

    def broken(*args, **kwargs):
        raise OSError('no job')
    monkeypatch.setattr(win_job, 'create_job', broken)
    monkeypatch.setattr(win_job, 'assign_process', broken)
    assert child_process.make_job() == (None, False)
    assert child_process.assign_job(7, Popen()) is False


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX children limit themselves')
def test_posix_needs_no_job_object():
    assert child_process.make_job() == (None, True)
    assert child_process.assign_job(None, Popen()) is True


SECRETS = {'SETHLANS_ADMIN_PASSWORD': 's3cret', 'SETHLANS_DB_PASSWORD': 'db', 'DATABASE_URL': 'mysql://u:p@h/d',
           'AWS_SECRET_ACCESS_KEY': 'k', 'PYTHONSTARTUP': 'evil.py'}


@pytest.mark.parametrize('platform, frozen, expected', [
    ('win32', True, {'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'TEMP', 'TMP'}),
    ('win32', False, {'SYSTEMROOT', 'SYSTEMDRIVE', 'WINDIR', 'PATH', 'TEMP', 'TMP', 'PYTHONPATH'}),
    ('linux', False, {'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR', 'PYTHONPATH'}),
    ('darwin', True, {'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TMPDIR'}),
], ids=['windows frozen', 'windows source', 'linux source', 'macos frozen'])
def test_the_child_gets_only_what_the_interpreter_needs(monkeypatch, platform, frozen, expected):
    """Security M6: no secret-looking variable of the manager reaches the reader child."""
    names = set(child_process.WINDOWS_ENV + child_process.POSIX_ENV + child_process.SOURCE_ENV)
    environ = {**{name: 'v' for name in names}, **SECRETS}
    monkeypatch.setattr(child_process, 'sys', SimpleNamespace(platform=platform))  # this module only
    monkeypatch.setattr(child_process, 'is_frozen', lambda: frozen)
    assert set(child_process.child_env(environ)) == expected


def test_spawn_passes_the_minimal_environment(monkeypatch):
    """Security M6: ``Popen`` gets ``env=child_env()``, never the inherited environment."""
    seen = {}
    monkeypatch.setenv('SETHLANS_ADMIN_PASSWORD', 's3cret')
    monkeypatch.setattr(child_process.subprocess, 'Popen', lambda argv, **kwargs: seen.update(kwargs) or 'proc')
    assert child_process.spawn(['child']) == 'proc'
    assert seen['env'] == child_process.child_env() and 'SETHLANS_ADMIN_PASSWORD' not in seen['env']
