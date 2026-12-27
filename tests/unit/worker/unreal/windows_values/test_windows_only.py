# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Lines a project has for Windows only (#755, UL-PIC-8)."""
import pytest

from sethlans_worker_agent.unreal_executor.windows_values import file_tree, ini_layers

from ._projects import SM6

WIN_FILE = 'Config/Windows/WindowsEngine.ini'
PLUGIN = {'Plugins/X/X.uplugin': {}}


def _refusal(key, source):
    return (f"This project sets {key} for Windows only ({source}). Move it to DefaultEngine.ini to render it on Linux "
            f"too.",)


@pytest.mark.parametrize('rel, text, key', [
    (WIN_FILE, '[SystemSettings]\nr.Shadow.Virtual.Enable=0', 'r.Shadow.Virtual.Enable'),
    ('Platforms/Windows/Config/WindowsEngine.ini', '[/Script/Engine.RendererSettings]\nr.X=1', 'r.X'),
    ('Plugins/X/Config/Windows/WindowsEngine.ini', '[ConsoleVariables]\nfoliage.Density=1', 'foliage.Density'),
    (WIN_FILE, '[Audio]\nMaxVoices=8', 'MaxVoices'),
    (WIN_FILE, '[ShaderPlatformConfig PCD3D_SM6]\nBindless=Off', 'Bindless'),
    ('Config/Windows/WindowsScalability.ini', '[ShadowQuality@3]\nQuality=1', 'Quality'),
    (WIN_FILE, '[ConsoleVariables]\nr.VRS.EnableSoftware=0', 'r.VRS.EnableSoftware'),   # passed in another section only
    ('Config/DefaultDeviceProfiles.ini', '[Windows DeviceProfile]\n+CVars=r.X=1', 'r.X'),
    ('Config/DefaultDeviceProfiles.ini', '[WindowsEditor DeviceProfile]\n+CVars=r.X=1', 'r.X'),
    ('Config/Windows/WindowsDeviceProfiles.ini', '[Windows DeviceProfile]\n+CVars=r.X=1', 'r.X'),
])
def test_a_windows_only_line_refuses_with_key_and_file(world, rel, text, key):
    """UL-PIC-8: never another picture without a word."""
    world.project({**PLUGIN, rel: text})
    assert world.check().refusals == _refusal(key, rel)


@pytest.mark.parametrize('rel, text', [
    (WIN_FILE, '[SystemSettings]\nr.D3D12.Bindless=1\nD3D12.X=1\nr.FreeSkeletalMeshBuffers=1'),
    (WIN_FILE, '[SystemSettings]\nr.Shared=1'),                      # the same as in the project's main file
    (WIN_FILE, '[SystemSettings]\n-r.NeverSet=1'),
    (WIN_FILE, '[/Script/Engine.Engine]\nGameEngine=/Script/Engine.GameEngine'),
    ('Config/Windows/Notes.ini', '[SystemSettings]\nr.X=1'),        # no name Unreal reads
    ('Plugins/Off/Config/Windows/WindowsEngine.ini', '[SystemSettings]\nr.X=1'),
    ('Config/DefaultDeviceProfiles.ini', '[Windows DeviceProfile]\n+CVars=r.FreeSkeletalMeshBuffers=1'),
    ('Config/DefaultDeviceProfiles.ini', '[Android_High DeviceProfile]\n+CVars=r.X=1'),
    ('Config/DefaultDeviceProfiles.ini',
     '[Windows DeviceProfile]\n+CVars=r.X=1\n[Linux DeviceProfile]\n+CVars=r.X=1'),
])
def test_lines_without_a_difference_do_not_refuse(world, rel, text):
    """UL-PIC-8: Direct3D keys, equal values, files and profiles that are never read."""
    world.project({'Plugins/Off/Off.uplugin': {'EnabledByDefault': False},
                   'Config/DefaultEngine.ini': SM6 + '[SystemSettings]\nr.Shared=1\n', rel: text})
    result = world.check()
    assert (result.refusals, result.warnings) == ((), ())


@pytest.mark.parametrize('rel, text, key', [
    ('Config/Linux/LinuxEngine.ini', '[SystemSettings]\nr.Nanite=0', 'r.Nanite'),
    ('Config/Unix/UnixEngine.ini', '[SystemSettings]\nr.Nanite=0', 'r.Nanite'),
    ('Config/DefaultDeviceProfiles.ini', '[Linux DeviceProfile]\n+CVars=r.X=1', 'r.X'),
    ('Config/DefaultDeviceProfiles.ini', '[LinuxEditor DeviceProfile]\nr.X=1', 'r.X'),
])
def test_a_line_for_the_other_system_only_warns(world, rel, text, key):
    """UL-PIC-8: it changes the picture against Windows, but the author asked for it."""
    world.project({rel: text})
    result = world.check()
    assert result.refusals == ()
    assert result.warnings == (f"This project sets {key} for Linux only ({rel}), so its picture or sound can differ from "
                               f"the one on Windows.",)


def test_another_setting_of_an_active_profile_only_warns(world):
    """UL-PIC-8: a texture group or a parent profile is named, not judged."""
    world.project({'Config/DefaultDeviceProfiles.ini': '[Windows DeviceProfile]\nBaseProfileName=Mine\n'})
    result = world.check()
    assert result.refusals == ()
    assert result.warnings == ("The project's Windows DeviceProfile sets BaseProfileName "
                               "(Config/DefaultDeviceProfiles.ini), which has no effect on Linux.",)


SAVED = 'Saved/Config/WindowsEditor/'


def test_saved_quality_levels_are_told(world):
    """UL-PIC-8: Unreal reads them back on Windows only; no refusal, for the file is no part of the project's design."""
    world.project({SAVED + 'gameusersettings.ini': '[ScalabilityGroups]\nsg.ShadowQuality=1\nsg.EffectsQuality=0\n'})
    result = world.check()
    assert result.refusals == ()
    assert result.warnings == ("Unreal on Windows saved quality levels in this project (Saved/Config/WindowsEditor/"
                               "gameusersettings.ini), which it does not read on Linux, so the picture can differ from the "
                               "one on Windows.",)


def test_a_saved_engine_setting_is_told_once(world):
    """UL-PIC-8."""
    world.project({SAVED + 'Engine.ini': '[SystemSettings]\nr.X=1\n[ConsoleVariables]\nr.X=2\nr.D3D12.Y=1\n'
                                         '[Core.System]\nPaths=../../../Engine/Content\n'})
    result = world.check()
    assert result.refusals == ()
    assert result.warnings == ("Unreal on Windows saved r.X in this project (Saved/Config/WindowsEditor/Engine.ini), which "
                               "it does not read on Linux, so the picture or sound can differ from the one on Windows.",)


@pytest.mark.parametrize('rel, text', [
    (SAVED + 'GameUserSettings.ini', '[/Script/Engine.GameUserSettings]\nResolutionSizeX=1920\n'),
    (SAVED + 'Engine.ini', '[Core.System]\nPaths=../../../Engine/Content\n'),
    (SAVED + 'EditorPerProjectUserSettings.ini', '[ScalabilityGroups]\nsg.ShadowQuality=1\n'),   # not read in a render
    ('Saved/Config/LinuxEditor/GameUserSettings.ini', '[ScalabilityGroups]\nsg.ShadowQuality=1\n'),
])
def test_other_saved_files_are_no_news(world, rel, text):
    """UL-PIC-8."""
    world.project({rel: text})
    result = world.check()
    assert (result.refusals, result.warnings) == ((), ())


def test_saved_files_count_in_the_limit_of_one_check(world, monkeypatch):
    """#755: the same budget as for the other files."""
    world.project({SAVED + 'Engine.ini': '[SystemSettings]\n' + 'r.X=1\n' * 50})
    assert world.check().refusals == ()
    monkeypatch.setattr(ini_layers, 'MAX_LINES', 50)
    assert world.check().refusals == (file_tree.TOO_MUCH,)
