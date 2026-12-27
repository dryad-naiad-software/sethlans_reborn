# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Windows values another system is given, and the platform settings that refuse or warn (#755)."""
import pytest

from sethlans_worker_agent.unreal_executor.windows_values import key_table, systems

from ._projects import ENGINE_ONLY, LIN, SM6, WIN

SECTIONS = {'r.VRS.EnableSoftware': 'SystemSettings', 'r.VRS.ContrastAdaptiveShading': 'SystemSettings',
            'PoolSizeVRAMPercentage': 'TextureStreaming', 'PlatformHeadroomDB': 'Audio'}
# every row of the table: a value that is nobody's default
ROWS = {
    'RayTracingMode': 'Inline', 'bGenerateNaniteFallbackMeshes': 'False', 'r.VRS.EnableSoftware': '0',
    'r.VRS.ContrastAdaptiveShading': '0', 'PoolSizeVRAMPercentage': '55', 'PlatformHeadroomDB': '-6',
    'AudioSampleRate': '44100', 'AudioMaxChannels': '32', 'AudioCallbackBufferFrameSize': '512',
    'AudioNumBuffersToEnqueue': '3', 'AudioNumSourceWorkers': '2', 'SpatializationPlugin': 'Resonance',
    'ReverbPlugin': 'Resonance', 'OcclusionPlugin': 'Resonance', 'SourceDataOverridePlugin': 'Other',
    'ModulationPlugin': 'Other', 'CompressionQualityModifier': '0.5', 'bResampleForDevice': 'True',
    'MaxSampleRate': '44100', 'HighSampleRate': '30000', 'MedSampleRate': '20000', 'LowSampleRate': '10000',
    'MinSampleRate': '6000', 'AutoStreamingThreshold': '2.5', 'CacheSizeKB': '32768', 'MaxChunkSizeOverrideKB': '64',
}
NOT_CARRIED = ("This project's Windows setting {key} ({source}) has a value that cannot be passed to Unreal on Linux. "
               "The farm renders it on Windows only.")


def _line(key, value):
    return f'[{SECTIONS[key]}]\n{key}={value}\n' if key in SECTIONS else f'{WIN}{key}={value}\n'


def test_a_plain_project_is_given_the_engines_own_differences(world):
    """UL-PIC-7, UL-SND-1: headroom, buffers, source workers and the two shading-rate switches; nothing that is equal."""
    result = world.check()
    assert {(key, value) for _section, key, value in result.entries} == set(ENGINE_ONLY.items())
    assert (result.refusals, result.warnings) == ((), ())
    assert 'PlatformHeadroomDB=-3' in result.summary.split(';')


def test_the_rows_here_are_the_whole_table():
    """UL-PIC-7: a key added to the table needs its row in this file."""
    assert set(ROWS) == {key.name for key in key_table.PASSED} | {key_table.RAY_TRACING_MODE}


@pytest.mark.parametrize('rel', ['Config/DefaultEngine.ini', 'Config/Windows/WindowsEngine.ini'])
@pytest.mark.parametrize('key', ROWS)
def test_every_key_of_the_table_reaches_the_other_system(world, key, rel):
    """UL-PIC-7: the project's value, from its main file or its Windows file, in the section the system reads."""
    world.project({rel: (SM6 if 'Default' in rel else '') + _line(key, ROWS[key])})
    if key.startswith('r.VRS') or key in ('PlatformHeadroomDB', 'PoolSizeVRAMPercentage'):
        world.engine({'Config/Linux/LinuxEngine.ini': f'[{SECTIONS[key]}]\n{key}=9\n'})  # applied after the project
    result = world.check()
    assert (SECTIONS.get(key, systems.LINUX.target_settings), key, ROWS[key]) in result.entries
    assert (result.refusals, result.warnings) == ((), ())


@pytest.mark.parametrize('extra, expected', [
    (WIN + 'AudioSampleRate=48000.0\nMaxChunkSizeOverrideKB=-1\nbResampleForDevice=0\nCacheSizeKB=0\n', {}),
    (LIN + 'AudioSampleRate=44100\n', {'AudioSampleRate': '48000'}),              # the Windows value wins
    (WIN + 'AudioMaxChannels=8\n' + LIN + 'AudioMaxChannels=8\n', {}),
    (WIN + 'ReverbPlugin=Built-in Reverb\n', {}),                                 # the editor's name for "none"
])
def test_only_a_real_difference_is_passed(world, extra, expected):
    """UL-PIC-7: values are compared by what the engine makes of them."""
    assert world.passed(extra) == expected


@pytest.mark.parametrize('windows, linux, passed, mode', [
    ('bEnableRayTracing=False\n', '', {'RayTracingMode': 'Disabled'}, 'Disabled'),
    ('RayTracingMode=Disabled\nbEnableRayTracing=True\n', '', {}, 'Full'),
    ('RayTracingMode=nonsense\n', '', {'RayTracingMode': 'Disabled'}, 'Disabled'),
    ('', 'bEnableRayTracing=False\n', {'RayTracingMode': 'Full', 'bEnableRayTracing': 'True'}, 'Full'),
])
def test_the_older_ray_tracing_switch_counts(world, windows, linux, passed, mode):
    """UL-PIC-7: the engine lets ``bEnableRayTracing`` win when it is there, on both systems."""
    assert world.passed(WIN + windows + LIN + linux) == passed
    assert world.check().ray_tracing_mode == mode


@pytest.mark.parametrize('value', ['Steam Audio', 'a,b', 'a]:b=c', '"a\\"b"', 'x' * 65])
def test_a_value_the_command_line_cannot_carry_refuses(world, value):
    """UL-PIC-8, UL-SND-1: a space, a comma or a quote is never quoted away; key and file are named."""
    result = world.check(f'AudioSampleRate={value}\n')
    assert result.refusals == (NOT_CARRIED.format(key='AudioSampleRate', source='Config/DefaultEngine.ini'),)
    assert 'AudioSampleRate' not in {key for _section, key, _value in result.entries}


def test_a_sound_plugin_name_the_command_line_cannot_carry(world):
    """UL-SND-1: refused with a way out, and the way out works."""
    refusal, = world.check('ReverbPlugin=Resonance Audio\n').refusals
    assert refusal == ("This project's Windows setting ReverbPlugin (Config/DefaultEngine.ini) names a plugin that cannot be "
                       "passed to Unreal on Linux. Name the same plugin in the project's Linux settings too, or render it "
                       "on Windows.")
    result = world.check('ReverbPlugin=Resonance Audio\n' + LIN + 'ReverbPlugin=Resonance Audio\n')
    assert (result.refusals, result.sound_plugins) == ((), {'ReverbPlugin': 'Resonance Audio'})


@pytest.mark.parametrize('windows', ['', 'ReverbPlugin=Built-in Reverb\n'])
def test_a_sound_plugin_for_the_other_system_only_is_turned_off(world, windows):
    """UL-SND-1: Windows uses none, so an empty name is passed, which Unreal reads as none."""
    result = world.check(windows + LIN + 'ReverbPlugin=Mine\n')
    assert (result.refusals, result.sound_plugins) == ((), {})
    assert (systems.LINUX.target_settings, 'ReverbPlugin', '') in result.entries


@pytest.mark.parametrize('lines, refused', [
    ('-D3D12TargetedShaderFormats=PCD3D_SM5\n+D3D12TargetedShaderFormats=PCD3D_SM5\n+D3D12TargetedShaderFormats=PCD3D_SM6\n',
     False),
    ('+TargetedRHIs=PCD3D_SM6\n', False),       # the older list
    ('', True),
    ('+D3D12TargetedShaderFormats=PCD3D_SM6\n-D3D12TargetedShaderFormats=PCD3D_SM6\n', True),
    ('+D3D11TargetedShaderFormats=PCD3D_SM6\n', True),
])
def test_a_project_without_shader_model_6_is_refused(world, lines, refused):
    """UL-PIC-2."""
    world.project({'Config/DefaultEngine.ini': WIN + lines})
    expected = ("This project uses the older shader model; the farm renders it on Windows only.",) if refused else ()
    assert world.check().refusals == expected


def test_distance_fields_off_for_windows_refuse(world):
    """UL-PIC-8: no other system has the key."""
    assert world.check('bEnableDistanceFields=True\n').refusals == ()
    refusal, = world.check('bEnableDistanceFields=False\n').refusals
    assert 'bEnableDistanceFields in Config/DefaultEngine.ini' in refusal


def test_ignored_and_unknown_platform_settings(world):
    """UL-PIC-8: known harmless keys are silent, an unknown one warns with its name and never refuses."""
    silent = ''.join(f'{key}=1\n' for key in key_table.IGNORED)
    result = world.check(silent + 'CacheSizeKB=0\nbInlineFirstAudioChunk=True\n')
    assert result.refusals == ()
    assert result.warnings == ("The project's Windows setting bInlineFirstAudioChunk (Config/DefaultEngine.ini) has no "
                               "effect on Linux; it was not checked for a difference.",)
