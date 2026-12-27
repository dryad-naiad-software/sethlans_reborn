# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The environment of an Unreal start on a Linux worker and the folder probe (#749, UL-ISO-1, UL-ISO-2)."""
import json
import subprocess
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import isolation_state, known_folder_probe, launch_env, user_state
from sethlans_worker_agent.utils import helper_process
from sethlans_worker_agent.utils.helper_process import HelperResult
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


@pytest.mark.parametrize('result, documents, error', [
    pytest.param(HelperResult(0, b'/d\nmore'), '/d', None, id='ended'),
    pytest.param(HelperResult(0), f'{PROFILE}/home/Documents', None, id='ended-and-said-nothing'),
    pytest.param(HelperResult(None, b'/d\nmore'), '/d', None, id='stopped-after-its-line'),
    pytest.param(HelperResult(None, b'x' * 4095, truncated=True), 'x' * 4094, None, id='prints-without-end'),
    pytest.param(HelperResult(None), None, 'TimeoutExpired', id='silent'),
    pytest.param(HelperResult(None, b'/half'), None, 'TimeoutExpired', id='stopped-within-its-line'),
    pytest.param(HelperResult(0, truncated=True), None, 'TimeoutExpired', id='its-child-holds-the-pipe'),
    pytest.param(HelperResult(None, b'/d\n', left_running=True), None, 'LeftRunning', id='cannot-be-ended'),
])
def test_the_line_unreal_reads_or_a_failed_probe(monkeypatch, result, documents, error):
    """UL-ISO-2, UL-PROC-3, #749: one line of at most 4,095 bytes; silence is not taken for an empty answer."""
    seen = []
    monkeypatch.setattr(helper_process, 'run', lambda argv, timeout_s, **kwargs: seen.append((timeout_s, kwargs)) or result)
    answer = known_folder_probe.probe_linux(FARM)
    assert answer['folders']['documents'] == documents and answer['errors'].get('documents') == error
    [(timeout_s, kwargs)] = seen
    assert (timeout_s, kwargs['max_output']) == (5, 4095)  # fgets() with a PATH_MAX buffer, less one
    assert timeout_s + kwargs['kill_wait_s'] < user_state.PROBE_TIMEOUT_SECONDS


def test_a_missing_program_means_the_home_folders_documents(monkeypatch):
    """UL-ISO-2: as for Unreal."""
    def missing(argv, timeout_s, **kwargs):
        raise FileNotFoundError(argv[0])
    monkeypatch.setattr(helper_process, 'run', missing)
    assert known_folder_probe.probe_linux(FARM)['folders']['documents'] == f'{PROFILE}/home/Documents'


def test_no_check_follows_one_whose_program_could_not_be_ended(monkeypatch):
    """UL-PROC-3: the periodic check and the one before a start would each leave another one behind."""
    output = json.dumps({'folders': {**GOOD, 'documents': None}, 'errors': {'documents': 'LeftRunning'}})
    starts = []

    def check(profile, clock):
        starts.append(profile)
        return user_state.evaluate_probe_output(output, profile, clock)
    monkeypatch.setattr(isolation_state, '_check', check)
    monkeypatch.setattr(user_state, 'repair_profile', lambda *args: 0)
    isolation_state.reset_for_tests()
    try:
        assert not isolation_state.register(PROFILE).ok
        assert not isolation_state.refresh(force=True).ok and not isolation_state.check_now(f'{PROFILE}-s1').ok
        assert len(starts) == 1 and isolation_state.reason()
    finally:
        isolation_state.reset_for_tests()


def test_a_final_failure_on_another_slot_is_the_computers(monkeypatch):
    """UL-PROC-3: the heartbeat says so at once; an ordinary failure there stays that slot's."""
    monkeypatch.setattr(user_state, 'repair_profile', lambda *args: 0)
    results = [user_state.KnownFolderResult(ok=True), user_state.KnownFolderResult(ok=False, reason='this slot'),
               user_state.KnownFolderResult(ok=False, reason='stuck', final=True)]
    monkeypatch.setattr(isolation_state, '_check', lambda profile, clock: results.pop(0))
    isolation_state.reset_for_tests()
    try:
        assert isolation_state.register(PROFILE).ok
        assert not isolation_state.check_now(f'{PROFILE}-s1').ok and isolation_state.reason() == ''
        assert not isolation_state.check_now(f'{PROFILE}-s1').ok and isolation_state.reason() == 'stuck'
    finally:
        isolation_state.reset_for_tests()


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
