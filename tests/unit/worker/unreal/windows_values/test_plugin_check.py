# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Project code and plugins without a build for the system (#755, UL-PIC-5)."""
import pytest

from sethlans_worker_agent.unreal_executor.windows_values import check

from ._projects import MODULES

CODE = {'Modules': [{'Name': 'M', 'Type': 'Runtime'}]}
WIN64 = {'Name': 'M', 'Type': 'Runtime', 'PlatformAllowList': ['Win64']}


def _uses(*plugins, **more):
    return {'Plugins': [{'Name': name, 'Enabled': True, **more} for name in plugins]}


def _refusals(world):
    """The same answer for a render and for a job that only lists the shots."""
    found = check.check_code(world.engine_root, world.uproject)
    result = world.check()
    assert (result.refusals, result.warnings) == (found.refusals, found.warnings)
    return found.refusals


def test_project_code_needs_a_build(world):
    """UL-PIC-5."""
    world.project({'P.uproject': CODE})
    refusal, = _refusals(world)
    assert refusal.startswith(f"This project has its own code without a Linux build ({MODULES} is missing)")
    world.project({MODULES: '{}'})
    assert _refusals(world) == ()


@pytest.mark.parametrize('uproject, plugin, refused', [
    ({}, CODE, True),                                                         # on unless something says otherwise
    ({}, {**CODE, 'EnabledByDefault': False}, False),
    (_uses('x'), {**CODE, 'EnabledByDefault': False}, True),
    ({'Plugins': [{'Name': 'X', 'Enabled': False}]}, CODE, False),
    (_uses('X', PlatformDenyList=['Win64']), CODE, False),                    # not on Windows either
    ({}, {'CanContainContent': True}, False),
    ({}, {'Modules': [{'Name': 'M', 'Type': 'Program'}]}, False),
])
def test_an_enabled_project_plugin_needs_a_build(world, uproject, plugin, refused):
    """UL-PIC-5: refused with the plugin's name; a plugin that is off or has no code is no fault."""
    world.project({'P.uproject': uproject, 'Plugins/Mine/X.uplugin': plugin})
    refusals = _refusals(world)
    assert [f"plugin X has no Linux build (Plugins/Mine/{MODULES}" in text for text in refusals] == [True] * refused
    world.project({f'Plugins/Mine/{MODULES}': '{}'})
    assert _refusals(world) == ()


def test_the_farms_own_plugin_is_left_out(world):
    """UL-PIC-5: the farm turns it off, and it says itself that it has no part in a render."""
    world.project({'P.uproject': _uses('SethlansUnreal'), 'Plugins/S/SethlansUnreal.uplugin': CODE})
    assert _refusals(world) == ()


@pytest.mark.parametrize('descriptor, refused', [
    ({'Modules': [WIN64]}, True),
    ({'Modules': [{'Name': 'M', 'Type': 'ClientOnly', 'WhitelistPlatforms': ['Win64']}]}, True),   # the older name
    ({'Modules': [{'Name': 'M', 'Type': 'Runtime', 'PlatformDenyList': ['Linux']}]}, True),
    ({'Modules': [{'Name': 'M', 'Type': 'Runtime', 'HasExplicitPlatforms': True}, WIN64]}, True),
    ({'Modules': [{'Name': 'M', 'Type': 'Runtime'}], 'SupportedTargetPlatforms': ['Win64']}, True),
    ({'Modules': [{'Name': 'M', 'Type': 'Runtime', 'PlatformAllowList': ['Win64', 'Linux']}]}, False),
    ({'Modules': [{**WIN64, 'Type': 'Editor'}]}, False),                       # a render does not load it
    ({'Modules': [WIN64], 'EnabledByDefault': True}, False),                   # the engine's own business
    ({}, False),
])
def test_an_engine_plugin_the_project_turns_on_must_exist_there(world, descriptor, refused):
    """UL-PIC-5: refused with the plugin's name."""
    world.engine({'Plugins/Experimental/Oidn/Oidn.uplugin': descriptor})
    world.project({'P.uproject': _uses('OIDN')})
    expected = ("This project uses the Unreal plugin Oidn, which does not exist on Linux. Render it on Windows.",)
    assert _refusals(world) == (expected if refused else ())


def test_a_partly_missing_plugin_and_a_media_player_only_warn(world):
    """UL-PIC-5, UL-PIC-6: the engine's own character plugin lacks a test module; videos have their own warning."""
    there = {'Name': 'Lib', 'Type': 'Runtime'}
    world.engine({'Plugins/Rig/Rig.uplugin': {'Modules': [there, {**WIN64, 'Name': 'LibTest'}]},
                  'Plugins/Wall/Wall.uplugin': {'Modules': [there, {**WIN64, 'Name': 'Sync'}]},
                  'Plugins/Media/Wmf/Wmf.uplugin': {'Modules': [WIN64]}})
    world.project({'P.uproject': _uses('Rig', 'Wall', 'Wmf')})
    assert _refusals(world) == ()
    assert world.check().warnings == ("These parts of the Unreal plugin Wall do not exist on Linux: Sync.",
                                      "This project uses the media player plugin Wmf, which does not exist on Linux.")


@pytest.mark.parametrize('name, refused', [
    ('RawInput', False), ('GPULightmass', False), ('OnlineSubsystemGDK', False),
    ('OptiXDenoise', True), ('SteamAudio', True), ('PSDImporter', True), ('NewIn59', True)])
def test_a_plugin_that_changes_no_picture_only_warns(world, name, refused):
    """UL-PIC-5: the closed list; any other name refuses, and so does a listed one this engine does not have."""
    world.project({'P.uproject': _uses(name.lower())})
    assert _refusals(world) == (f"This project needs the Unreal plugin {name.lower()}, which is not in the Unreal Engine "
                                f"of this computer.",)
    world.engine({f'Plugins/{name}/{name}.uplugin': {'Modules': [WIN64]}})
    assert len(_refusals(world)) == refused
    assert world.check().warnings == (() if refused else (
        f"This project turns on the Unreal plugin {name}, which does not exist on Linux. It changes no picture or sound.",))


def test_an_engine_plugin_of_a_project_plugin_counts(world):
    """UL-PIC-5: a project plugin turns it on for the project."""
    world.engine({'Plugins/Oidn/Oidn.uplugin': {'Modules': [WIN64]}})
    world.project({'Plugins/X/X.uplugin': _uses('Oidn')})
    assert len(_refusals(world)) == 1


def test_the_project_may_turn_off_what_a_plugin_asks_for(world):
    """UL-PIC-5: the project's own entry decides, as in Unreal."""
    world.project({'Plugins/X/X.uplugin': _uses('Y'), 'Plugins/Y/Y.uplugin': {**CODE, 'EnabledByDefault': False}})
    assert len(_refusals(world)) == 1
    world.project({'P.uproject': {'Plugins': [{'Name': 'Y', 'Enabled': False}]}})
    assert _refusals(world) == ()


@pytest.mark.parametrize('optional', [True, False])
def test_a_plugin_this_engine_does_not_have(world, optional):
    """UL-PIC-5."""
    world.project({'P.uproject': _uses('Bought', Optional=optional)})
    assert _refusals(world) == (() if optional else (
        "This project needs the Unreal plugin Bought, which is not in the Unreal Engine of this computer.",))


def test_descriptors_are_read_as_unreal_reads_them(world):
    """UL-PIC-5: a comma after the last item, any case, the first of a repeated field; the engine's files have all."""
    world.engine({'Plugins/Oidn/Oidn.uplugin': '{"modules": [{"name": "M,]", "TYPE": "Runtime", '
                                               '"PlatformAllowList": ["Win64",], }, ], "Modules": [], }'})
    world.project({'P.uproject': _uses('Oidn')})
    assert len(_refusals(world)) == 1


@pytest.mark.parametrize('text', ['{', '[]', '[' * 100000, '"' + '\\"' * 200000],
                         ids=['cut off', 'a list', 'deep', 'an open string'])
def test_a_broken_project_file_is_refused_quickly(world, text):
    """UL-PIC-5: an untrusted file costs one pass and never an exception."""
    world.project({'P.uproject': text})
    assert _refusals(world) == ("Project file P.uproject is not a valid Unreal project or plugin file.",)
