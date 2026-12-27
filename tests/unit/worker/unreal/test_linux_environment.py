# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The environment of an Unreal start on a Linux worker and the folder probe (#749, UL-ISO-1, UL-ISO-2)."""
import io
import json
import subprocess
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import isolation_state, known_folder_probe, launch_env, user_state
from tests._unreal_system import LINUX, pin_system

PROFILE = '/srv/uecache/ueprofile'
PARAMS = '/srv/uecache/j/42/params.json'
DESKTOP = {  # a worker started from a desktop session, with secrets in its environment
    'PATH': '/usr/local/bin:/opt/sethlans/_internal:/usr/bin::bin:/bundle/x:/bundlex', 'LANG': 'de_DE.UTF-8',
    'LC_ALL': 'C.UTF-8', 'LC_TIME': 'en_GB.UTF-8', 'TZ': 'Europe/Berlin', 'USER': 'render', 'LOGNAME': 'render',
    'HOME': '/home/render', 'TMPDIR': '/tmp', 'XDG_RUNTIME_DIR': '/run/user/1000', 'XDG_CONFIG_HOME': '/home/render/.c',
    'DISPLAY': ':0', 'WAYLAND_DISPLAY': 'wayland-0', 'DBUS_SESSION_BUS_ADDRESS': 'unix:path=/run/user/1000/bus',
    'SSH_AUTH_SOCK': '/run/user/1000/ssh', 'AWS_SECRET_ACCESS_KEY': 'secret', 'SETHLANS_API_TOKEN': 'secret',
    'LD_PRELOAD': '/x.so', 'LD_LIBRARY_PATH': '/opt/sethlans/_internal', 'VK_ICD_FILENAMES': '/x.json',
    'VK_LOADER_LAYERS_ENABLE': 'x', 'MESA_VK_DEVICE_SELECT': '1002:744c', 'DRI_PRIME': '1', 'CUDA_VISIBLE_DEVICES': '1',
    'UE-ZenDataPath': '/x', 'PYTHONPATH': '/x', 'LCX': 'x', 'NODEVICE_SELECT': '0',
}
PASSED = {'PATH': '/usr/local/bin:/usr/bin:/bundlex', 'LANG': 'de_DE.UTF-8', 'LC_ALL': 'C.UTF-8',
          'LC_TIME': 'en_GB.UTF-8', 'TZ': 'Europe/Berlin', 'USER': 'render', 'LOGNAME': 'render'}
FARM = {'HOME': f'{PROFILE}/home', 'XDG_CONFIG_HOME': f'{PROFILE}/home/.config',
        'XDG_DATA_HOME': f'{PROFILE}/home/.local/share', 'XDG_STATE_HOME': f'{PROFILE}/home/.local/state',
        'XDG_CACHE_HOME': f'{PROFILE}/home/.cache', 'XDG_RUNTIME_DIR': f'{PROFILE}/run', 'TMPDIR': f'{PROFILE}/tmp',
        'NODEVICE_SELECT': '1'}


@pytest.fixture(autouse=True)
def on_linux(monkeypatch):
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(launch_env, 'os', SimpleNamespace(environ=DESKTOP))
    monkeypatch.setattr(launch_env, 'sys', SimpleNamespace(_MEIPASS='/bundle'))


def test_a_desktop_environment_goes_in_and_only_the_allowed_names_come_out():
    """UL-ISO-1: built from nothing; ``PATH`` without relative parts and the worker's own bundle."""
    assert launch_env.build(PROFILE) == {**PASSED, **FARM}
    assert launch_env.build(PROFILE, PARAMS) == {**PASSED, **FARM, 'SETHLANS_UE_JOB_PARAMS': PARAMS}


def test_a_bare_environment_gives_no_empty_path():
    """UL-ISO-1: an empty ``PATH`` part would mean the current folder."""
    assert launch_env.build(PROFILE, base_env={'PATH': '.:'}) == FARM


@pytest.mark.parametrize('params', [None, PARAMS])
def test_the_built_environment_passes_the_check(params):
    """UL-ISO-1."""
    user_state.check_isolated_env(launch_env.build(PROFILE, params), PROFILE)


@pytest.mark.parametrize('name', ['LD_PRELOAD', 'AWS_SECRET_ACCESS_KEY', 'VK_ICD_FILENAMES'])
def test_any_other_name_stops_the_start(name):
    """UL-ISO-1."""
    with pytest.raises(user_state.IsolationError, match=name):
        user_state.check_isolated_env({**launch_env.build(PROFILE), name: DESKTOP[name]}, PROFILE)


@pytest.mark.parametrize('name', ['PATH', 'HOME', 'NODEVICE_SELECT'])
def test_a_wrong_or_missing_value_stops_the_start(name):
    """UL-ISO-1: also another slot's profile, or the worker's own value."""
    good = launch_env.build(PROFILE)
    with pytest.raises(user_state.IsolationError, match=name):
        user_state.check_isolated_env({**good, name: good[name] + 'x'}, PROFILE)
    del good[name]
    with pytest.raises(user_state.IsolationError, match=name):
        user_state.check_isolated_env(good, PROFILE)


def test_a_parameter_file_that_is_not_a_full_path_stops_the_start():
    """UL-ISO-1."""
    with pytest.raises(user_state.IsolationError, match='SETHLANS_UE_JOB_PARAMS'):
        user_state.check_isolated_env({**launch_env.build(PROFILE), 'SETHLANS_UE_JOB_PARAMS': 'p.json'}, PROFILE)


# --- the probe ---

@pytest.mark.parametrize('output, documents', [
    (f'{PROFILE}/home/Documents\n', f'{PROFILE}/home/Documents'),
    ('/home/render/Dokumente\nsecond line\n', '/home/render/Dokumente'),
    ('', f'{PROFILE}/home/Documents'),      # the program is missing
    ('\n', f'{PROFILE}/home/Documents'),
])
def test_the_probe_finds_documents_as_unreal_does(output, documents):
    """UL-ISO-2: the first line of ``xdg-user-dir``, else the home folder's."""
    seen = {}
    answer = known_folder_probe.probe_linux({**FARM, 'LD_LIBRARY_PATH': '/bundle'}, lambda env: seen.update(env) or output)
    assert answer == {'schema': 1, 'errors': {}, 'folders': {
        'home': f'{PROFILE}/home', 'documents': documents, 'temp': f'{PROFILE}/tmp'}}
    assert seen == FARM  # the libraries of a packaged worker are not for a system program


@pytest.mark.parametrize('environ, folder, value', [({'HOME': '/h'}, 'temp', '/var/tmp'), ({}, 'home', None)])
def test_the_probe_without_the_farms_variables(environ, folder, value):
    """UL-ISO-2: Unreal's own fallback is reported, not hidden."""
    assert known_folder_probe.probe_linux(environ, lambda env: '')['folders'].get(folder) == value


def test_a_hanging_xdg_user_dir_is_a_failed_probe():
    """UL-ISO-2."""
    def hangs(env):
        raise subprocess.TimeoutExpired('xdg-user-dir', 5)
    answer = known_folder_probe.probe_linux(FARM, hangs)
    assert answer['folders']['documents'] is None and answer['errors'] == {'documents': 'TimeoutExpired'}


class _Program:
    """Stands in for the started ``xdg-user-dir``."""

    def __init__(self, stdout):
        self.stdout, self.calls = stdout, []

    def kill(self):
        self.calls.append('kill')

    def wait(self):
        self.calls.append('wait')


def _started(monkeypatch, stdout):
    program = _Program(stdout)
    monkeypatch.setattr(known_folder_probe.subprocess, 'Popen', lambda argv, **kwargs: program)
    return program


def test_only_the_line_unreal_reads_is_read(monkeypatch):
    """UL-ISO-2, #749: a program that prints without end fills no memory, and is ended."""
    class Endless(io.RawIOBase):
        given = 0

        def readable(self):
            return True

        def readinto(self, buffer):
            buffer[:] = b'x' * len(buffer)
            self.given += len(buffer)
            return len(buffer)
    endless = Endless()
    program = _started(monkeypatch, io.BufferedReader(endless))
    documents = known_folder_probe.probe_linux(FARM)['folders']['documents']
    assert set(documents) == {'x'} and len(documents) == 4094  # fgets() with a PATH_MAX buffer, less one
    assert endless.given <= 2 * io.DEFAULT_BUFFER_SIZE and program.calls == ['kill', 'wait']


def test_a_program_that_says_nothing_is_ended_and_no_answer(monkeypatch):
    """UL-ISO-2, #749: the end of the read that the kill brings is not taken for an empty answer."""
    ended = threading.Event()

    class Silent:
        def readline(self, _limit):
            ended.wait()
            return b''
    program = _started(monkeypatch, Silent())
    monkeypatch.setattr(program, 'kill', ended.set)
    monkeypatch.setattr(known_folder_probe, 'XDG_TIMEOUT_SECONDS', 0.01)
    answer = known_folder_probe.probe_linux(FARM)
    assert ended.is_set() and program.calls == ['wait']
    assert answer['folders']['documents'] is None and answer['errors'] == {'documents': 'TimeoutExpired'}


def test_a_missing_program_means_the_home_folders_documents(monkeypatch):
    """UL-ISO-2: as for Unreal."""
    def missing(argv, **kwargs):
        raise FileNotFoundError(argv[0])
    monkeypatch.setattr(known_folder_probe.subprocess, 'Popen', missing)
    assert known_folder_probe.probe_linux(FARM)['folders']['documents'] == f'{PROFILE}/home/Documents'


def _check(folders):
    seen = {}

    def run(argv, **kwargs):
        seen.update(kwargs)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps({'folders': folders, 'errors': {}}), stderr='')
    return user_state.check_known_folders(PROFILE, run=run, clock=lambda: 1.0), seen


GOOD = {'home': f'{PROFILE}/home', 'documents': f'{PROFILE}/home/Documents/', 'temp': f'{PROFILE}/tmp'}


def test_the_probe_runs_in_the_environment_of_a_start():
    """UL-ISO-2, UL-ISO-1."""
    result, seen = _check(GOOD)
    assert result.ok and seen['env'] == {**PASSED, **FARM}


@pytest.mark.parametrize('name, path, label', [
    ('documents', '/home/render/Documents', 'Documents'), ('temp', '/var/tmp', 'the temp folder'),
    ('home', '/home/render', 'the home folder'), ('documents', None, 'Documents')])
def test_a_folder_outside_the_farm_profile_fails_in_plain_words(name, path, label):
    """UL-ISO-2: no word about Windows."""
    result, _seen = _check({**GOOD, name: path})
    assert not result.ok and result.folder == label
    assert result.reason.startswith(f'Unreal would leave its own folders on this computer ({label} ')


def test_a_changed_documents_setting_is_put_right_before_the_periodic_check(tmp_path, monkeypatch):
    """UL-ISO-2, #749: a failed check keeps jobs away, so the repair before a start would never run."""
    profile = tmp_path / 'ueprofile'
    (tmp_path / 'trash').mkdir()
    user_state.ensure_profile(profile)
    setting = profile / 'home/.config/user-dirs.dirs'
    good = setting.read_bytes()

    def check(checked, clock):
        assert checked == profile
        right = setting.is_file() and setting.read_bytes() == good
        return user_state.KnownFolderResult(ok=right, reason='' if right else 'changed', checked_at=clock())
    monkeypatch.setattr(isolation_state, '_check', check)
    isolation_state.reset_for_tests()
    try:
        assert isolation_state.register(profile).ok
        setting.write_bytes(b'XDG_DOCUMENTS_DIR="/home/render"\n')
        assert isolation_state.refresh(force=True).ok and setting.read_bytes() == good
        monkeypatch.setattr(user_state, 'repair_profile', lambda *args: (_ for _ in ()).throw(OSError('x')))
        assert not isolation_state.refresh(force=True).ok
    finally:
        isolation_state.reset_for_tests()


def test_until_the_probe_has_run_the_reason_is_the_systems_own():
    """UL-ISO-2."""
    isolation_state.reset_for_tests()
    isolation_state.expect()
    try:
        assert 'has not run yet' in isolation_state.reason() and 'Windows' not in isolation_state.reason()
    finally:
        isolation_state.reset_for_tests()
