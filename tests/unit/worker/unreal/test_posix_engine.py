# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which engine folders a Linux worker accepts, and how a refusal is told (#749, UL-ENG-1, UL-ENG-2)."""
import errno
import logging
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import capabilities, detection, posix_engine, posix_facts, system_table
from tests._unreal_system import LINUX, pin_system
from tests._unreal_worker_state import enable_unreal, unreal_runtime_reset  # noqa: F401

from ._posix_fakes import BUILD_VERSION, ENGINE, PROGRAMS, ROOT_DISK, STRANGER, WORKER, engine_computer, mount_line

pytestmark = pytest.mark.usefixtures('unreal_runtime_reset')

BINARIES = f'{ENGINE}/Engine/Binaries/Linux'


@pytest.fixture()
def facts(monkeypatch):
    pin_system(monkeypatch, LINUX)
    made = engine_computer()
    monkeypatch.setattr(posix_facts, 'current', made)
    detection._config_rejections_logged.clear()
    return made


def examine(path=ENGINE):
    return posix_engine.examine(path, system_table.LINUX)


@pytest.mark.parametrize('root', [ENGINE, '/opt/Unreal Engines/UE 5.8'])
def test_a_good_engine(facts, monkeypatch, root):
    """UL-ENG-1, UL-CMD-1: supported, with spaces in its path and a slash at the end."""
    monkeypatch.setattr(posix_facts, 'current', engine_computer(root))
    found, = detection.detect_engines(engine_paths=f' {root}/ :{root}')
    assert found.supported and found.build == '5.8.4-58902052' and found.source == 'config'
    assert found.root.as_posix() == root
    assert found.editor_cmd.as_posix() == f'{root}/Engine/Binaries/Linux/UnrealEditor-Cmd'


@pytest.mark.parametrize('name', PROGRAMS)
@pytest.mark.parametrize('spoil, text', [
    (lambda f, p: f.file(p, mode=0o644), 'chmod +x'),
    (lambda f, p: f.file(p, mode=0o4755), 'set-user-id'),
    (lambda f, p: f.file(p, mode=0o2755), 'set-user-id'),
    (lambda f, p: f.capabilities.add(p), 'file capabilities'),
    (lambda f, p: f.not_runnable.add(p), 'may not run'),
], ids=['no-execute-bit', 'setuid', 'setgid', 'capability', 'not-allowed'])
def test_a_program_the_worker_must_not_run(facts, name, spoil, text):
    """UL-ENG-1: each program, each with its own text."""
    spoil(facts, f'{BINARIES}/{name}')
    root, reason = examine()
    assert root == '' and reason.startswith((name, "the worker's account may not run " + name)) and text in reason


@pytest.mark.parametrize('spoil, text', [
    (lambda f: f.nodes.pop(f'{BINARIES}/UnrealEditor-Cmd'), 'no Unreal Engine in this folder'),
    (lambda f: f.nodes.pop(f'{ENGINE}/Engine/Build/Build.version'), 'no Unreal Engine in this folder'),
    (lambda f: f.nodes.pop(ENGINE), 'no Unreal Engine in this folder'),
    (lambda f: f.nodes.pop(f'{BINARIES}/zenserver'), 'zenserver is missing'),
    (lambda f: f.link(f'{BINARIES}/ShaderCompileWorker', '/bin/true'), 'ShaderCompileWorker is missing'),
    (lambda f: f.folder('/opt', 0o777), 'every account may write to /opt'),
    (lambda f: f.folder(BINARIES, 0o775, WORKER, 100), f'a group may write to {BINARIES}'),
    (lambda f: f.folder(f'{ENGINE}/Engine', 0o755, STRANGER), f'another account owns {ENGINE}/Engine'),
    (lambda f: f.folder(ENGINE, 0o1777), f'every account may write to {ENGINE};'),
    (lambda f: f.folder(f'{ENGINE}/Engine/Build', 0o1777), f'every account may write to {ENGINE}/Engine/Build'),
    (lambda f: setattr(f, 'mounts', ROOT_DISK + mount_line(9, 22, BINARIES, 'nfs4')), 'type nfs4'),
], ids=['editor', 'version', 'folder', 'zen', 'link', 'parent', 'programs', 'engine', 'sticky-engine', 'sticky-build',
        'mount'])
def test_a_folder_that_is_refused(facts, spoil, text):
    """UL-ENG-1, UL-ENG-3: missing parts, and rights from the root folder down to the programs."""
    spoil(facts)
    assert examine()[0] == '' and text in examine()[1]


LIBRARY = f'{BINARIES}/libUnrealEditor-Core.so'


@pytest.mark.parametrize('path', [LIBRARY, f'{BINARIES}/UnrealEditor-Cmd'])
@pytest.mark.parametrize('mode, uid, gid, text', [
    (0o757, 0, 0, f'remove that right (chmod o-w "{BINARIES}"/*)'),
    (0o1757, 0, 0, 'every account may write to'),
    (0o775, WORKER, 100, f'remove that right (chmod g-w "{BINARIES}"/*)'),
    (0o755, STRANGER, 0, 'another account owns'),
], ids=['others', 'sticky', 'group', 'owner'])
def test_a_program_file_somebody_else_can_change_is_refused(facts, path, mode, uid, gid, text):
    """UL-ENG-3: a library beside the editor runs as the editor does; the folder is listed once."""
    facts.file(path, mode=mode, uid=uid, gid=gid)
    root, reason = examine()
    assert root == '' and path in reason and text in reason and facts.listed == [BINARIES]


def test_program_files_of_the_workers_own_group_are_fine(facts):
    """UL-ENG-3: how an engine unpacked by the worker's account looks on many systems; links are not judged."""
    facts.file(LIBRARY, mode=0o775, uid=WORKER, gid=WORKER)
    facts.link(f'{BINARIES}/libx.so', 'libx.so.1', uid=STRANGER)
    assert examine() == (ENGINE, '')
    facts.access_lists.add(LIBRARY)
    assert f'a group may write to {LIBRARY}' in examine()[1]


@pytest.mark.parametrize('path', ['opt/UE_5.8', 'C:\\UE_5.8', '/opt/../opt/UE_5.8', '/opt/./UE_5.8', '/opt/"UE'])
def test_a_path_that_is_not_a_full_plain_path_is_refused_untouched(facts, path):
    """UL-CMD-1."""
    assert 'full path' in examine(path)[1] and facts.touched == []


def _snapshot(monkeypatch, installs):
    """The worker's report on an opened Linux worker that found ``installs``."""
    enable_unreal(monkeypatch, installs=installs)
    pin_system(monkeypatch, LINUX)
    monkeypatch.setenv(system_table.LINUX.test_variable, '1')
    return capabilities.snapshot()


def test_the_reason_reaches_the_log_and_the_report(facts, monkeypatch, caplog):
    """UL-ENG-2: one warning per folder and reason; the reason is given when no engine is left."""
    facts.file(f'{BINARIES}/zenserver', mode=0o644)
    with caplog.at_level(logging.WARNING, logger=detection.__name__):
        installs = [detection.detect_engines(engine_paths=ENGINE) for _ in range(2)][0]
    assert [ENGINE in record.getMessage() and 'chmod +x' in record.getMessage() for record in caplog.records] == [True]
    snapshot = _snapshot(monkeypatch, installs)
    assert snapshot['enabled'] is False and snapshot['installs'] == []
    assert snapshot['disabled_reason'].startswith('no usable Unreal Engine: zenserver is not executable')


def test_a_good_engine_beside_a_refused_one_is_used(facts, monkeypatch):
    """UL-ENG-2: a refused folder only matters when nothing else is left."""
    installs = detection.detect_engines(engine_paths=f'/srv/none:{ENGINE}')
    assert [install.supported for install in installs] == [True, False]
    assert _snapshot(monkeypatch, installs)['enabled'] is True


@pytest.mark.parametrize('engine_paths, text', [('', 'engine_paths'), (ENGINE, 'UE 5.7 not supported')])
def test_no_path_and_an_unsupported_engine_have_their_own_reason(facts, monkeypatch, engine_paths, text):
    """UL-ENG-2."""
    facts.texts[f'{ENGINE}/Engine/Build/Build.version'] = BUILD_VERSION.replace('"MinorVersion": 8', '"MinorVersion": 7')
    installs = detection.detect_engines(engine_paths=engine_paths)
    assert text in _snapshot(monkeypatch, installs)['disabled_reason']


@pytest.mark.parametrize('ask, attribute', [
    ('has_capability', 'security.capability'), ('has_access_list', 'system.posix_acl_access')])
@pytest.mark.parametrize('error, answer', [(errno.ENODATA, False), (errno.ENOTSUP, False), (None, True)])
def test_the_file_attributes(monkeypatch, ask, attribute, error, answer):
    """UL-ENG-1, UL-ENG-3: no such attribute, or a file system without attributes, means none."""
    def getxattr(path, name, follow_symlinks):
        assert name == attribute and follow_symlinks is False
        if error is not None:
            raise OSError(error, 'x')
        return b'\x01'
    monkeypatch.setattr(posix_facts, 'os', SimpleNamespace(getxattr=getxattr))
    assert getattr(posix_facts.PosixFacts(), ask)('/x') is answer


@pytest.mark.parametrize('ask', ['has_capability', 'has_access_list'])
def test_an_unreadable_attribute_refuses_the_engine(facts, monkeypatch, ask):
    """UL-ENG-1: what cannot be read is not taken for fine."""
    def denied(path):
        raise PermissionError(errno.EACCES, 'x')
    monkeypatch.setattr(facts, ask, denied)
    facts.file(LIBRARY, mode=0o775, uid=WORKER, gid=WORKER)
    assert examine() == ('', 'the engine folder cannot be checked (PermissionError)')
