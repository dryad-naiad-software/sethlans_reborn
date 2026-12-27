# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The farm profile on a Linux worker: folders, files, config layers, left-overs (#749, UL-ISO-1..4, UL-ZEN-1)."""
import os
from pathlib import Path

import pytest

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import (
    pilot_csv, prelaunch, profile_config, profile_housekeeping, profile_leftovers, user_state, zen_private)
from tests._unreal_system import LINUX, WINDOWS, pin_system

EPIC = 'home/.config/Epic'
USER_DIRS = b'XDG_DOCUMENTS_DIR="$HOME/Documents"\n'


@pytest.fixture()
def profile(tmp_path, monkeypatch):
    pin_system(monkeypatch, LINUX)
    (tmp_path / 'trash').mkdir()
    made = tmp_path / 'ueprofile'
    user_state.ensure_profile(made)
    return made


def _link(path, target):
    try:
        os.symlink(target, path, target_is_directory=Path(target).is_dir())
    except (OSError, NotImplementedError):
        pytest.skip('this account may not make links')


def _below(root, paths):
    return sorted(Path(path).relative_to(root).as_posix() for path in paths)


def test_the_folders_and_the_file_of_the_profile(profile):
    """UL-ISO-1: everything the environment points at exists, and Documents is set to the farm's."""
    folders = [path for path in profile.rglob('*') if path.is_dir()]
    assert _below(profile, folders) == ['home', 'home/.cache', 'home/.config', 'home/.local', 'home/.local/share',
                                        'home/.local/state', 'home/Documents', 'run', 'tmp']
    assert (profile / 'home/.config/user-dirs.dirs').read_bytes() == USER_DIRS
    assert user_state.missing_folders(profile) == ()
    if os.name == 'posix':
        assert {path.stat().st_mode & 0o777 for path in [profile, *folders]} == {0o700}


@pytest.mark.parametrize('spoil', [
    lambda path: path.write_bytes(b'XDG_DOCUMENTS_DIR="/home/render/Documents"\n'),
    lambda path: path.unlink(),
    lambda path: (path.unlink(), path.mkdir(), (path / 'x').write_bytes(b'x')),
], ids=['changed', 'gone', 'a-folder'])
def test_the_documents_setting_is_put_right_before_a_start(profile, spoil):
    """UL-ISO-2: a project may have changed it."""
    path = profile / 'home/.config/user-dirs.dirs'
    spoil(path)
    user_state.repair_profile(profile, profile.parent / 'trash')
    assert path.read_bytes() == USER_DIRS and os.listdir(path.parent) == ['user-dirs.dirs']


def test_a_link_in_place_of_the_documents_setting_is_replaced_not_followed(profile):
    """UL-ISO-2."""
    outside, path = profile.parent / 'outside', profile / 'home/.config/user-dirs.dirs'
    outside.write_bytes(b'mine')
    path.unlink()
    _link(path, outside)
    user_state.repair_profile(profile, profile.parent / 'trash')
    assert outside.read_bytes() == b'mine' and not path.is_symlink() and path.read_bytes() == USER_DIRS


def test_where_unreal_keeps_its_files(profile):
    """UL-ISO-3: the config layers, logs, captures and Zen programs of a Linux engine (UL-ZEN-1: both Zen files)."""
    assert [layer.relative_to(profile).as_posix() for layer in profile_config.config_layers(profile)] == [
        f'{EPIC}/UnrealEngine/5.8/Saved/Config', f'{EPIC}/Unreal Engine/Engine/Config',
        'home/Documents/Unreal Engine/Engine/Config']
    assert ['/'.join(parts) for parts in profile_housekeeping.trimmed_dirs()] == [
        f'{EPIC}/UnrealEngine/5.8/Saved/Logs', f'{EPIC}/UnrealEngine/5.8/Saved/crash-reports']
    assert _below(profile, [pilot_csv.csv_dir(profile)]) == [f'{EPIC}/UnrealEngine/5.8/Saved/Profiling/CSV']
    assert zen_private.zenserver_images(['/opt/UE_5.8'], '/srv/ue/ueprofile') == {
        '/opt/UE_5.8/Engine/Binaries/Linux/zenserver',
        f'/srv/ue/ueprofile/{EPIC}/UnrealEngine/Common/Zen/Install/zenserver'}


def test_console_variables_of_any_system_but_the_other_two_count(profile, tmp_path):
    """Unreal's name for the system is part of the section, so every name but the other systems' counts (#749)."""
    ini = tmp_path / 'Engine/Config/ConsoleVariables.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[Startup]\na=1\n[Startup_Linux]\nb=1\n[STARTUP_Unix]\nc=1\n[Startup_Windows]\nd=1\n'
                   '[Startup_Mac]\ne=1\n[StartupX]\nf=1\n[Startup_WindowsX]\ng=1\n')
    assert profile_config.count_engine_cvars(tmp_path).names == ('a', 'b', 'c', 'g')


def test_a_setting_in_a_linux_config_layer_resets_the_layers(profile):
    """UL-ISO-4 beside the driver settings: the same rule as on Windows, in the Linux folders."""
    ini = profile / EPIC / 'UnrealEngine/5.8/Saved/Config/x/Engine.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[ConsoleVariables]\nr.ScreenPercentage=10\n')
    result = profile_config.scan_farm_profile_config(profile, profile.parent / 'trash')
    assert result.ok and result.reset == 1 and not ini.exists()


def test_the_start_of_the_worker_empties_the_temp_folder(profile):
    """UL-ISO-3."""
    (profile / 'tmp/left').write_bytes(b'x')
    assert profile_housekeeping.housekeeping(profile).temp_removed == 1 and os.listdir(profile / 'tmp') == []


LEFT = ['home/.local/share/vulkan/implicit_layer.d/evil.json', 'home/.config/vulkan/loader_settings.d/s.json',
        'home/.config/vulkan/icd.d/evil.json', 'home/.drirc', 'home/.asoundrc', 'home/.nv/nvidia-application-profiles-rc',
        'home/.nv/nvidia-application-profiles-rc.d/evil', 'home/.nv/nvidia-application-profile-globals-rc',
        'home/.config/alsa/asoundrc', 'home/Documents/UnrealEngine/Python/init_unreal.py',
        'home/.local/lib/python3.11/site-packages/x.pth', 'home/.config/pip/pip.conf', 'home/.pip/pip.conf']
KEPT = ['home/Documents/UnrealEngine/x', 'home/.nv/GLCache/x', 'home/.cache/mesa_shader_cache/x', 'home/.config/Epic/x',
        'home/.local/share/other/x', 'home/.local/lib/other/x']


def _plant(profile, names):
    for name in names:
        (profile / name).parent.mkdir(parents=True, exist_ok=True)
        (profile / name).write_bytes(b'x')


def test_what_a_project_left_for_drivers_and_sound_is_gone_before_the_start(profile, monkeypatch):
    """UL-ISO-4: through the check every start runs; shader caches stay."""
    _plant(profile, LEFT + KEPT)
    cache = profile.parent
    seen = prelaunch.check_before_launch(
        cache, 8668, (), first_launch=False, zen_check=lambda *args, **kwargs: '',
        port_check=lambda *args, **kwargs: type('Ports', (), {'ok': True}))
    assert seen.ok and [name for name in LEFT if fs_safe.lexists(profile / name)] == []
    assert not (profile / 'home/.local/share/vulkan').exists() and not (profile / 'home/.config/vulkan').exists()
    assert all((profile / name).exists() for name in KEPT) and os.listdir(cache / 'trash') == []


@pytest.mark.parametrize('name', ['home/.nv', 'home/.config/vulkan'])
def test_a_link_on_the_way_is_removed_as_a_link(profile, name):
    """UL-ISO-4: what it leads to is not touched."""
    outside = profile.parent / 'outside'
    _plant(outside, ['nvidia-application-profiles-rc'])
    _link(profile / name, outside)
    assert profile_leftovers.remove(profile, profile.parent / 'trash') == ''
    assert not fs_safe.lexists(profile / name) and os.listdir(outside) == ['nvidia-application-profiles-rc']


def test_a_folder_that_cannot_be_moved_is_opened_and_tried_once_more(profile, monkeypatch):
    """UL-ISO-4, #749: with the folder it lies in; a second refusal is final."""
    opened, refused, move = [], [], fs_safe.move_aside
    monkeypatch.setattr(profile_leftovers.os, 'chmod',
                        lambda path, mode: opened.append((Path(path).name, mode)) if refused else None)

    def once_refused(path, trash):
        if refused:
            return move(path, trash)
        refused.append(path)
        return None
    monkeypatch.setattr(fs_safe, 'move_aside', once_refused)
    _plant(profile, ['home/.config/vulkan/loader_settings.d/s.json'])
    assert profile_leftovers.remove(profile, profile.parent / 'trash') == ''
    assert opened[:2] == [('.config', 0o700), ('vulkan', 0o700)] and not (profile / 'home/.config/vulkan').exists()


@pytest.mark.skipif(os.name != 'posix' or not hasattr(os, 'geteuid') or os.geteuid() == 0,
                    reason='needs POSIX rights, which do not bind root')
def test_folders_without_write_permission_are_moved(profile):
    """UL-ISO-4, #749: the real rights, on the folder itself and on the one it lies in."""
    _plant(profile, ['home/.config/vulkan/icd.d/x.json', 'home/.nv/nvidia-application-profiles-rc'])
    for name in ('home/.config/vulkan', 'home/.nv'):
        os.chmod(profile / name, 0o500)
    assert profile_leftovers.remove(profile, profile.parent / 'trash') == ''
    assert not (profile / 'home/.config/vulkan').exists() and os.listdir(profile / 'home/.nv') == []


@pytest.mark.skipif(os.name != 'posix' or not hasattr(os, 'geteuid') or os.geteuid() == 0,
                    reason='needs POSIX rights, which do not bind root')
@pytest.mark.parametrize('closed', ['', 'home', 'home/.config', 'home/.nv', EPIC, f'{EPIC}/UnrealEngine/5.8/Saved/Config'])
def test_a_folder_closed_to_everybody_does_not_block_the_slot(profile, closed):
    """#749: a project may set mode 000 on any of them; the check before the next start opens them again."""
    saved = f'{EPIC}/UnrealEngine/5.8/Saved/Config/Linux/Engine.ini'
    _plant(profile, ['home/.nv/nvidia-application-profiles-rc', saved])
    os.chmod(profile / closed, 0)
    trash = profile.parent / 'trash'
    assert user_state.repair_profile(profile, trash) == 0
    result = profile_config.scan_farm_profile_config(profile, trash)
    assert result.ok and os.listdir(profile / 'home/.nv') == [] and (profile / saved).exists()


def test_a_link_that_cannot_be_moved_changes_no_rights_behind_it(profile, monkeypatch):
    """UL-ISO-4."""
    outside = profile.parent / 'outside'
    outside.mkdir()
    _link(profile / 'home/.config/vulkan', outside)
    opened = []
    monkeypatch.setattr(profile_leftovers.os, 'chmod', lambda path, mode: opened.append(Path(path).name))
    monkeypatch.setattr(fs_safe, 'move_aside', lambda path, trash: None)
    assert 'could not move' in profile_leftovers.remove(profile, profile.parent / 'trash')
    assert '.config' in opened and 'vulkan' not in opened


def test_what_cannot_be_moved_stops_the_start(profile, monkeypatch):
    """UL-ISO-4."""
    _plant(profile, ['home/.drirc'])
    monkeypatch.setattr(fs_safe, 'move_aside', lambda path, trash: None)
    result = profile_config.scan_farm_profile_config(profile, profile.parent / 'trash')
    assert not result.ok and '.drirc' in result.error


def test_what_another_thread_took_at_the_same_moment_is_gone_not_in_the_way(profile, monkeypatch):
    """#754: a start and the card map's thread may clean the same profile; the slower one must not stop its start."""
    (profile / 'home').mkdir(parents=True, exist_ok=True)
    for name in ('.drirc', '.asoundrc'):
        (profile / 'home' / name).write_text('x')
    move = fs_safe.move_aside

    def beaten(path, trash):
        if Path(path).name == '.drirc' and fs_safe.lexists(path):
            Path(path).unlink()
        return move(path, trash)
    monkeypatch.setattr(profile_leftovers.fs_safe, 'move_aside', beaten)
    assert profile_leftovers.remove(profile, profile.parent / 'trash') == ''
    assert not (profile / 'home/.asoundrc').exists()        # the rest of the list is still gone through


def test_what_only_linux_lists_is_not_looked_for_on_windows(profile, monkeypatch):
    """UL-WIN-1."""
    _plant(profile, ['home/.drirc'])
    pin_system(monkeypatch, WINDOWS)
    assert profile_leftovers.remove(profile, profile.parent / 'trash') == '' and (profile / 'home/.drirc').exists()
