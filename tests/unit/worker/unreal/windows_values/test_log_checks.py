# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a finished start's log means for the job (#755)."""
import pytest

from sethlans_worker_agent.unreal_executor.windows_values import log_checks, log_lines
from sethlans_worker_agent.unreal_executor.windows_values.log_lines import LogReader

P = '[2026.12.27-10.00.00:000][ 12]'
SM6 = [P + 'LogVulkanRHI: Display: Vulkan RHI ShaderPlatform for SM6: VULKAN_SM6.',
       P + 'LogCsvProfiler: Display: Metadata set : rhifeaturelevel="SM6"']
RT_ON = P + 'LogRendererCore: Ray tracing is enabled. Reason: r.RayTracing=1 and r.RayTracing.EnableOnDemand=0.'
RT_DYNAMIC = P + 'LogRendererCore: Ray tracing is enabled (dynamic). Reason: r.RayTracing=1 and r.RayTracing.EnableOnDemand=1.'
RT_BY_SETTING = P + 'LogRendererCore: Ray tracing is disabled. Reason: r.RayTracing=1 and r.RayTracing.EnableOnDemand=0.'
RT_OFF = P + 'LogRendererCore: Ray tracing is disabled. Reason: not supported by current RHI.'
SHADERS_ON = 'LogRendererCore: Ray tracing shaders are enabled.'
SHADERS_OFF = P + 'LogRendererCore: Ray tracing shaders are disabled.'
OLD_MESA = P + 'LogVulkanRHI: Warning: Using MESA RADV version prior to 26.X.X, ray tracing disabled.'
NO_PLUGIN = [f'{P}LogAudio: Display: Audio {kind} Plugin: None (built-in).' for kind in ('Spatialization', 'Reverb',
                                                                                         'Occlusion')]
MIXER = P + 'LogAudioMixer: Display: \tSample Rate:\t\t\t\t  48000'
CANNOT_PLAY = P + ('LogMediaUtils: Error: Cannot play {}, because none of the enabled media player plug-ins support it:')


def _facts(*lines):
    reader = LogReader()
    for line in lines:
        reader.line(line)
    return reader.facts


@pytest.mark.parametrize('lines, good', [
    (SM6, True),
    (SM6[:1], False),
    ([SM6[0], SM6[1].replace('SM6', 'SM5')], False),
    ([P + 'LogConfig: Set CVar ' + line for line in SM6], False),   # repeated inside another line
])
def test_shader_model_6_must_be_in_the_log(lines, good):
    """UL-PIC-1: proof that the render ran at shader model 6."""
    assert log_checks.shader_model(_facts(*lines)) == ('' if good else log_checks.NO_SM6)


@pytest.mark.parametrize('lines, mode, reason', [
    ([RT_ON, SHADERS_ON], 'Full', None),
    ([RT_DYNAMIC, SHADERS_ON], 'Full', None),
    ([RT_ON, SHADERS_OFF], 'Inline', None),
    ([RT_BY_SETTING, SHADERS_ON], 'Full', None),                      # the project's own switches, as on Windows
    ([RT_ON, SHADERS_OFF], 'Full', ''),
    ([RT_OFF], 'Full', ' (not supported by current RHI)'),
    ([OLD_MESA, RT_OFF], 'Inline', ' (Using MESA RADV version prior to 26.X.X, ray tracing disabled)'),
    ([], 'Full', ''),
])
def test_ray_tracing_must_be_on_when_the_project_needs_it(lines, mode, reason):
    """UL-PIC-3: without the good lines the project is refused, with the driver's own reason when there is one."""
    facts = _facts(*lines)
    expected = '' if reason is None else log_checks.NO_RAY_TRACING.format(reason=reason)
    assert log_checks.ray_tracing(facts, True, mode) == expected
    assert log_checks.ray_tracing(facts, False, mode) == ''


@pytest.mark.parametrize('lines, refused', [
    ([], False),                                            # it ended before it said anything
    ([SM6[1].replace('SM6', 'SM5')], True),
    (SM6 + [OLD_MESA, RT_OFF], True),
    (SM6 + [RT_ON], False),
])
def test_a_start_that_failed_is_refused_only_for_what_its_log_says(lines, refused):
    """UL-PIC-1, UL-PIC-3: a crash at the start keeps its own reason."""
    assert bool(log_checks.picture(_facts(*lines), True, 'Full', finished=False)) is refused
    assert log_checks.picture(_facts(*lines), True, 'Full') != ''
    assert log_checks.picture(_facts(), False, 'Full') == log_checks.NO_SM6


def test_a_good_log_is_read_from_its_file(tmp_path):
    """UL-PIC-1, UL-PIC-3: the whole file, through the bounded reader."""
    log = tmp_path / 'render.log'
    log.write_text('\r\n'.join(['Log file open', *SM6, RT_DYNAMIC, SHADERS_ON, *NO_PLUGIN, MIXER]), encoding='utf-8')
    facts = log_lines.read(log)
    assert (log_checks.picture(facts, True, 'Full'), log_checks.sound(facts, {}, 'Linux')) == ('', '')
    assert log_checks.sound(facts, {'ReverbPlugin': 'Mine'}, 'Linux') != ''


def test_every_category_that_is_read_is_turned_on():
    """UL-PIC-1: a project may hide a category; the caller adds the Vulkan one itself."""
    asked = dict(item.split() for item in log_lines.LOG_CATEGORIES.split(','))
    read = {category.rstrip(': ') for category in LogReader()._readers}
    assert set(asked) == read - {'LogVulkanRHI'}
    # as Unreal has them: the lines of the first are no more than that, and the second also warns
    assert (asked['LogRendererCore'], asked['LogMediaUtils']) == ('Log', 'Log')


def test_long_and_dirty_log_texts_are_cut_and_cleaned():
    """UL-PIC-3, UL-PIC-6."""
    facts = _facts(RT_OFF.replace('not supported', 'no\x1b' * 500), P + 'LogAudio: Audio Reverb Plugin: a\x07b',
                   *(CANNOT_PLAY.format(f'file://{"d" * 500}/{name}\x07.mp4') for name in 'ab'))
    assert len(facts.ray_tracing_reason) == 300 and '\x1b' not in facts.ray_tracing_reason
    assert (facts.sound_plugins, facts.videos) == ({'ReverbPlugin': 'ab'}, ['a.mp4', 'b.mp4'])


@pytest.mark.parametrize('key, line', [
    ('SpatializationPlugin', 'LogAudio: Display: Audio Spatialization Plugin: Mine is external send: 0'),
    ('ReverbPlugin', 'LogAudio: Display: Audio Reverb Plugin: Mine'),
    ('OcclusionPlugin', 'LogAudio: Display: Audio Occlusion Plugin: Mine'),
    ('ModulationPlugin', 'LogAudio: Display: Audio Modulation Plugin: Mine'),
    ('SourceDataOverridePlugin', 'LogAudio: Display: Audio Source Data Override Plugin: Mine'),
])
def test_a_named_sound_plugin_must_be_in_use(key, line):
    """UL-SND-1: the built-in sound, another plugin or no line at all refuses the sound job."""
    refusal = (f"This project uses the sound plugin Mine ({key}), which Unreal did not load on Linux. The farm renders "
               f"its sound on Windows only.")
    assert log_checks.sound(_facts(P + line), {key: 'Mine'}, 'Linux') == ''
    for other in ([], [line.replace('Mine', 'None (built-in).')], [line.replace('Mine', 'Mine 2')]):
        assert log_checks.sound(_facts(*other), {key: 'Mine'}, 'Linux') == refusal
    assert log_checks.sound(_facts(), {}, 'Linux') == ''


def test_a_denoiser_that_could_not_be_made_fails_the_render():
    """UL-PIC-5."""
    assert log_checks.denoiser(_facts(P + 'LogNNEDenoiser: Error: Could not create denoiser!')) == log_checks.NO_DENOISER
    assert log_checks.denoiser(_facts(P + 'LogNNEDenoiser: Created denoiser')) == ''


def test_videos_become_one_warning_with_the_first_names():
    """UL-PIC-6: each file once, no folders, and how many more there are."""
    lines = [CANNOT_PLAY.format(f'file://D:/P/Content/Movies/{name}.mp4') for name in 'aabcde']
    assert log_checks.videos(_facts(*lines[:2]), 'Linux') == (
        "This project shows videos that do not play on Linux: a.mp4. Use an image sequence.")
    assert log_checks.videos(_facts(*lines), 'Linux') == (
        "This project shows videos that do not play on Linux: a.mp4, b.mp4, c.mp4 and 2 more. Use an image sequence.")
    assert log_checks.videos(_facts(), 'Linux') == ''
