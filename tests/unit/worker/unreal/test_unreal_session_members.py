# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-PROC-1, UL-PROC-2: the members of the launched session, their ledger marks and what the next start removes."""
import json
import os
import subprocess
from types import SimpleNamespace

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import (
    image_names, orphans, process_session, process_start, vram, zen_start)
from sethlans_worker_agent.unreal_executor.runner_monitor import Members
from sethlans_worker_agent.unreal_executor.runner_types import UnconfinedLaunchError
from shared.process_mark import ProcessGone, StartMark

from tests._unreal_system import LINUX, MACOS, WINDOWS, pin_system

from ._process_runner_world import World
from ._runner_fakes import ROOT_PID, FakePs

BIN = '/opt/UE_5.8/Engine/Binaries/Linux/'
EDITOR, SHADERS, REPORTER = BIN + 'UnrealEditor-Cmd', BIN + 'ShaderCompileWorker', BIN + 'CrashReportClientEditor'
BOOT = 'boot-1'


class Cut(FakePs):
    """As on Linux: the process name is cut to 15 characters."""

    def name(self):
        return super().name()[:15]


@pytest.fixture
def linux_names(monkeypatch):
    pin_system(monkeypatch, LINUX)


def _session(procs, sids):
    def factory(pid):
        if pid not in procs or not procs[pid].alive:
            raise psutil.NoSuchProcess(pid)
        return procs[pid]

    def getsid(pid):
        if pid not in sids:
            raise ProcessLookupError(pid)
        return sids[pid]
    session = process_session.RootSession(ROOT_PID, 50.0, getsid, factory)
    return session, factory


@pytest.mark.parametrize('exe, system, kinds', [
    (EDITOR, LINUX, 'e'), (SHADERS, LINUX, 's'), (REPORTER, LINUX, 'c'),
    (BIN + 'CrashReportClient.sh', LINUX, ''), (EDITOR, WINDOWS, ''),
    ('C:/UE/CrashReportClientEditor.exe', WINDOWS, 'c'),
    ('C:\\UE\\ShaderCompileWorker.exe', WINDOWS, 's'),
    (BIN + 'zenserver', LINUX, 'z'), ('C:/UE/zenserver.exe', WINDOWS, 'z'),
    ('C:/UE/zenserver.exe', MACOS, ''), (EDITOR, MACOS, ''), (SHADERS, MACOS, ''), (REPORTER, MACOS, ''),
])
def test_a_program_is_told_by_the_file_name_of_its_image(monkeypatch, exe, system, kinds):
    """UL-PROC-2: never by the process name, which Linux cuts; no system without a record has any."""
    pin_system(monkeypatch, system)
    name = image_names.program_name(Cut(7, exe=exe))
    checks = {'e': image_names.is_editor, 's': image_names.is_shader_worker, 'c': image_names.is_crash_reporter,
              'z': image_names.is_zen}
    assert ''.join(kind for kind, check in checks.items() if check(name)) == kinds


def test_the_members_are_the_tree_and_the_session_once_each(linux_names, monkeypatch):
    """UL-PROC-1: an orphan of the session is one, a process of another session is not."""
    root = Cut(ROOT_PID, exe=EDITOR)
    child, orphan, other = Cut(2, exe=EDITOR), Cut(3, exe=SHADERS), Cut(4, exe=EDITOR)
    root.kids = [child]
    procs = {proc.pid: proc for proc in (root, child, orphan, other)}
    session, factory = _session(procs, {ROOT_PID: ROOT_PID, 2: ROOT_PID, 3: ROOT_PID, 4: 4})
    members = Members(ROOT_PID, session=session, process_factory=factory,
                      process_iter=lambda: session.candidates(lambda: procs))
    assert [proc.pid for proc in members.current()] == members.listed == [ROOT_PID, 2, 3]
    assert members.shader_workers  # by the image, although its process name is cut


def test_the_runner_gives_the_members_to_the_memory_readers(tmp_path, monkeypatch):
    """UL-PROC-1: the PIDs count for the job's card memory and are published until the launch has ended."""
    monkeypatch.setattr(os, 'getsid', lambda pid: ROOT_PID, raising=False)
    world = World(tmp_path)
    seen = []

    def reading(_timeout):
        seen.append(process_session.live_pids())
        world.root.alive = False
        return SimpleNamespace(taken_at=1.0, gpus=[SimpleNamespace(index=0, used_mb=900, total_mb=8000, card_key='k')],
                               per_pid={'k': {ROOT_PID: 700, 5: 100}})
    outcome = world.run(world.spec(vram_sample=reading), windows=False, exit_wait_s=0)
    assert seen == [{ROOT_PID}] and process_session.live_pids() == frozenset()
    assert outcome.vram.max_job == {0: 700}


def test_a_member_that_is_no_descendant_any_more_counts_as_the_farms(monkeypatch):
    """UL-PROC-1: its card memory would read as another program's, and the gate would wait for it."""
    child = SimpleNamespace(pid=11)
    me = SimpleNamespace(pid=10, children=lambda recursive: [child])
    monkeypatch.setattr(vram.psutil, 'Process', lambda pid: me)
    process_session.publish(20, [20, 21])
    process_session.publish(30, [30])
    try:
        assert vram.sethlans_pids() == {10, 11, 20, 21, 30}
        process_session.forget(20)
        assert vram.sethlans_pids() == {10, 11, 30}
        me.children = lambda recursive: (_ for _ in ()).throw(psutil.AccessDenied(10))
        assert vram.sethlans_pids() == {os.getpid(), 30}
    finally:
        process_session.forget(20)
        process_session.forget(30)


def _ledger(tmp_path, proc, mark):
    path = tmp_path / 'j' / '1-a' / 'procs.json'
    path.parent.mkdir(parents=True)
    members = Members(proc.pid, ledger_path=path, process_factory=lambda pid: proc, start_mark=mark)
    members.write_ledger([proc])
    return path, members


def _entries(path):
    return json.loads(path.read_text())['procs'] if path.exists() else []


def test_the_ledger_has_the_start_mark_and_the_image_after_the_exec(tmp_path):
    """UL-PROC-2: a member first seen between fork and exec still has its parent's image."""
    proc = FakePs(7, exe=EDITOR)
    path, members = _ledger(tmp_path, proc, lambda pid: StartMark(4711, BOOT))
    proc._exe = SHADERS
    members.write_ledger([proc])
    assert _entries(path) == [{'pid': 7, 'create_time': 50.0, 'exe': SHADERS, 'started': 4711, 'boot_id': BOOT}]


def test_a_member_whose_mark_cannot_be_its_own_is_not_noted(tmp_path):
    """UL-PROC-2: it ended while its mark was read, so the mark may be another process's."""
    proc = FakePs(7, exe=EDITOR)

    def mark(_pid):
        proc.alive = False
        return StartMark(4711, BOOT)
    proc.create_time = lambda: 50.0
    assert _entries(_ledger(tmp_path, proc, mark)[0]) == []


class Left(FakePs):
    def cmdline(self):
        return []


def _sweep(tmp_path, monkeypatch, entry, mark, ctime=50.0):
    proc = Left(7, exe=REPORTER, ctime=ctime)
    monkeypatch.setattr(orphans.zen_private, 'owned_by_worker', lambda proc, sid=None: True)
    monkeypatch.setattr(orphans, 'wait_gone', lambda procs, timeout_s: [])
    folder = tmp_path / 'j' / '1-a'
    folder.mkdir(parents=True)
    (folder / 'procs.json').write_text(json.dumps({'procs': [dict({'pid': 7, 'exe': REPORTER}, **entry)]}))

    def start_mark(_pid):
        if mark is None:
            raise ProcessGone(7)
        return mark
    orphans.sweep(str(tmp_path), ['/opt/UE_5.8'], process_iter=lambda: [proc], process_factory=lambda pid: proc,
                  start_mark=start_mark)
    return proc.killed


@pytest.mark.parametrize('entry, mark, killed', [
    pytest.param({'create_time': 50.0, 'started': 9, 'boot_id': BOOT}, StartMark(9, BOOT), True, id='the-same'),
    pytest.param({'create_time': 3650.0, 'started': 9, 'boot_id': BOOT}, StartMark(9, BOOT), True, id='clock-moved'),
    pytest.param({'create_time': 50.0, 'started': 9, 'boot_id': 'boot-0'}, StartMark(9, BOOT), False, id='other-boot'),
    pytest.param({'create_time': 50.0, 'started': 8, 'boot_id': BOOT}, StartMark(9, BOOT), False, id='pid-reused'),
    pytest.param({'create_time': 50.0}, StartMark(9, BOOT), False, id='no-mark'),
    pytest.param({'create_time': 50.0, 'started': 9, 'boot_id': BOOT}, None, False, id='gone'),
])
def test_the_sweep_goes_by_the_start_mark(tmp_path, monkeypatch, linux_names, entry, mark, killed):
    """UL-PROC-2: an hour's clock correction changes nothing, a later process on the PID is left alone."""
    assert _sweep(tmp_path, monkeypatch, entry, mark) is killed


def test_a_crash_reporter_of_the_farm_is_swept_without_a_ledger(tmp_path, monkeypatch, linux_names):
    """UL-PROC-2: matched by the file name of its program."""
    proc = Left(7, exe=REPORTER)
    proc.cmdline = lambda: [REPORTER, f'-abslog={tmp_path}/x']
    monkeypatch.setattr(orphans.zen_private, 'owned_by_worker', lambda proc: True)
    monkeypatch.setattr(orphans, 'wait_gone', lambda procs, timeout_s: [])
    orphans.sweep(str(tmp_path), ['/opt/UE_5.8'], process_iter=lambda: [proc])
    assert proc.killed


def test_nothing_is_swept_where_unreal_cannot_render(tmp_path, monkeypatch):
    """UL-PROC-2: the worker started nothing there, and which program is somebody's Zen is not known."""
    pin_system(monkeypatch, MACOS)
    assert not _sweep(tmp_path, monkeypatch, {'create_time': 50.0, 'started': 9, 'boot_id': BOOT}, StartMark(9, BOOT))


class Foreign:
    """Another account's process. Its image may not be read, and its command line may never come."""

    pid = 7

    def uids(self):
        return SimpleNamespace(real=1001)

    def __getattr__(self, name):
        raise AssertionError(f"{name} of another account's process was used")


def test_another_accounts_process_is_only_asked_for_its_owner(tmp_path, monkeypatch, linux_names):
    """UL-PROC-2, UL-ZEN-2: by the sweep, with and without a ledger entry, and by the stop of the slot's Zen."""
    monkeypatch.setattr(orphans.zen_private, 'sys', SimpleNamespace(platform='linux'))
    monkeypatch.setattr(os, 'geteuid', lambda: 1000, raising=False)
    folder = tmp_path / 'j' / '1-a'
    folder.mkdir(parents=True)
    (folder / 'procs.json').write_text(json.dumps({'procs': [{'pid': 7, 'exe': EDITOR, 'started': 9, 'boot_id': BOOT}]}))
    result = orphans.sweep(str(tmp_path), ['/opt/UE_5.8'], process_iter=lambda: [Foreign()],
                           process_factory=lambda pid: Foreign(), start_mark=lambda pid: StartMark(9, BOOT))
    assert result == orphans.SweepResult()
    assert zen_start.stop_slot_zen(str(tmp_path), 0, process_iter=lambda: [Foreign()]) == []


@pytest.fixture
def start(mocker):
    mocker.patch.object(process_start, 'PLATFORM', 'linux')
    popen = mocker.patch.object(process_start.subprocess, 'Popen')
    mocker.patch.object(process_start.child_guard, 'add')
    prctl = mocker.Mock(return_value=0)
    mocker.patch.object(process_start.parent_death, 'load_prctl', return_value=prctl)
    mocker.patch.object(process_start.parent_death.signal, 'SIGKILL', 9, create=True)  # absent on Windows
    return SimpleNamespace(popen=popen, prctl=prctl)


def test_unreal_ends_with_the_worker_and_gains_no_rights(start, mocker):
    """UL-PROC-2: PR_SET_NO_NEW_PRIVS (38) and PR_SET_PDEATHSIG (1), in a session of its own."""
    process_start.popen(['editor'], cwd='/x')
    kwargs = start.popen.call_args.kwargs
    mocker.patch.object(os, 'getppid', return_value=os.getpid(), create=True)
    kwargs['preexec_fn']()
    assert [call.args for call in start.prctl.call_args_list] == [(38, 1, 0, 0, 0), (1, 9, 0, 0, 0)]
    assert kwargs['start_new_session'] is True and kwargs['cwd'] == '/x'


def test_unreal_does_not_start_when_it_cannot_be_tied_to_the_worker(start, mocker):
    """UL-PROC-2: refused by the kernel, or no ``prctl`` at all."""
    process_start.popen(['editor'])
    start.prctl.return_value = -1
    with pytest.raises(OSError):
        start.popen.call_args.kwargs['preexec_fn']()
    start.popen.side_effect = subprocess.SubprocessError('Exception occurred in preexec_fn.')
    with pytest.raises(UnconfinedLaunchError):
        process_start.popen(['editor'])
    start.popen.reset_mock()
    process_start.parent_death.load_prctl.side_effect = OSError
    with pytest.raises(UnconfinedLaunchError):
        process_start.popen(['editor'])
    start.popen.assert_not_called()
