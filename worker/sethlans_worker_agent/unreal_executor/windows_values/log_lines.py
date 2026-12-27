# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What an Unreal log says about the picture and the sound (#755).

``read(path)`` reads a whole log (``OSError`` when it cannot be opened);
``LogReader.line(text)`` takes it line by line, ``facts`` holds what was said.
Only whole lines count: the category stands at the start of the line, after
Unreal's optional ``[time][frame]`` prefix, so a value the engine repeats
inside another line cannot match. A project could still write whole lines
through quoted ini values: ``forged_lines`` refuses such a project.

A project can also hide a category (``[Core.Log]``). ``LOG_CATEGORIES`` turns
the ones read here on again: part of the one ``-LogCmds=`` argument of every
start whose log is read, joined with the caller's own ``LogVulkanRHI Log``.

The texts are those of Unreal 5.8.4: ``VulkanRHI.cpp``, ``RenderUtils.cpp``,
``CsvProfiler.cpp``, ``NNEDenoiserViewExtension.cpp``, ``AudioDevice.cpp``,
``MediaPlayerFacade.cpp``.
"""
import re
from dataclasses import dataclass, field
from typing import Dict, List

from sethlans_worker_agent.unreal_executor.log_tail import iter_log_lines
from sethlans_worker_agent.unreal_executor.windows_values.wording import MAX_LOG_TEXT, clean

LOG_CATEGORIES = ('LogRendererCore Log, LogCsvProfiler Display, LogAudio Display, LogMediaUtils Log, '
                  'LogNNEDenoiser Error')

MAX_VIDEOS = 200

_PREFIX = re.compile(r'(?:\[[^\]]{0,40}\]\[\s{0,20}\d{1,20}\])?', re.ASCII)
_SM6_PLATFORM = re.compile(r'LogVulkanRHI: (?:Display: )?Vulkan RHI ShaderPlatform for SM6: (\w+)', re.ASCII)
_FEATURE_LEVEL = re.compile(r'LogCsvProfiler: (?:Display: )?Metadata set : rhifeaturelevel="(\w+)"', re.ASCII)
_RAY_TRACING = re.compile(r'LogRendererCore: (?:Display: )?Ray tracing is (enabled|disabled)\b(.*)', re.ASCII)
_RAY_SHADERS = re.compile(r'LogRendererCore: (?:Display: )?Ray tracing shaders are (enabled|disabled)\.', re.ASCII)
# UE_LOGF of the settings: r.RayTracing is on, but both ways to use it are off; the same happens on Windows
_BY_SETTING = re.compile(r'[^.]*\. Reason: r\.RayTracing=[1-9]\d* and r\.RayTracing\.EnableOnDemand=0\.', re.ASCII)
_DRIVER_REASONS = ('Vulkan RayTracing disabled because', 'acceleration structures in the mutable descriptor set',
                   'Using MESA RADV version prior to', 'Using AMD Propriertary Driver')
_DENOISER = re.compile(r'LogNNEDenoiser: Error: Could not create denoiser')
_SOUND_PLUGIN = re.compile(r'LogAudio: (?:Display: )?Audio (Spatialization|Reverb|Occlusion|Modulation|Source Data Override)'
                           r' Plugin: (.{1,300})', re.ASCII)
_EXTERNAL_SEND = re.compile(r' is external send: \d+\s*$', re.ASCII)
_VIDEO = re.compile(r'LogMediaUtils: Error: Cannot play (.*?)(?:, because none of the enabled media player plug-ins support it'
                    r'|: no media player plug-ins are installed and enabled)')


@dataclass
class LogFacts:
    """``''`` and ``False``: the log did not say."""
    sm6_platform: str = ''          # the shader platform Vulkan has for shader model 6
    feature_level: str = ''         # the shader model the start runs at
    ray_tracing: str = ''           # 'enabled', 'disabled' or 'by_setting' (off by the project's own switches)
    ray_tracing_reason: str = ''    # Unreal's reason for 'disabled'
    ray_tracing_shaders: str = ''   # 'enabled' or 'disabled'
    driver_reason: str = ''         # what the Vulkan part said about the driver
    denoiser_failed: bool = False
    sound_plugins: Dict[str, str] = field(default_factory=dict)   # the setting's key -> the plugin in use
    videos: List[str] = field(default_factory=list)               # the file names of what cannot be played, each once


class LogReader:

    def __init__(self):
        self.facts = LogFacts()
        self._readers = {'LogVulkanRHI: ': self._vulkan, 'LogRendererCore: ': self._renderer,
                         'LogCsvProfiler: ': self._csv, 'LogAudio: ': self._audio,
                         'LogNNEDenoiser: ': self._denoiser, 'LogMediaUtils: ': self._media}

    def line(self, text: str) -> None:
        start = _PREFIX.match(text).end()
        reader = self._readers.get(text[start:text.find(' ', start) + 1])
        if reader is not None:
            reader(text[start:])

    def _vulkan(self, text: str) -> None:
        found = _SM6_PLATFORM.match(text)
        if found:
            self.facts.sm6_platform = found.group(1)
        elif not self.facts.driver_reason and any(reason in text for reason in _DRIVER_REASONS):
            message = text[len('LogVulkanRHI: '):]
            self.facts.driver_reason = clean(re.sub(r'^(?:Display|Warning): ', '', message).strip(), MAX_LOG_TEXT)

    def _csv(self, text: str) -> None:
        found = _FEATURE_LEVEL.match(text)
        if found:
            self.facts.feature_level = found.group(1)

    def _renderer(self, text: str) -> None:
        shaders = _RAY_SHADERS.match(text)
        if shaders:
            self.facts.ray_tracing_shaders = shaders.group(1)
            return
        found = _RAY_TRACING.match(text)
        if not found:
            return
        self.facts.ray_tracing = found.group(1)
        if found.group(1) == 'disabled':
            self.facts.ray_tracing_reason = clean(found.group(2).partition('Reason: ')[2].strip(), MAX_LOG_TEXT)
            if _BY_SETTING.match(found.group(2)):
                self.facts.ray_tracing = 'by_setting'

    def _audio(self, text: str) -> None:
        found = _SOUND_PLUGIN.match(text)
        if found:
            key = found.group(1).replace(' ', '') + 'Plugin'
            self.facts.sound_plugins[key] = clean(_EXTERNAL_SEND.sub('', found.group(2)).strip(), MAX_LOG_TEXT)

    def _denoiser(self, text: str) -> None:
        if _DENOISER.match(text):
            self.facts.denoiser_failed = True

    def _media(self, text: str) -> None:
        found = _VIDEO.match(text)
        if not found or len(self.facts.videos) >= MAX_VIDEOS:
            return
        address = found.group(1)
        name = clean(address.replace('\\', '/').rstrip('/').rpartition('/')[2] or address)
        if name not in self.facts.videos:
            self.facts.videos.append(name)


def read(path) -> LogFacts:
    reader = LogReader()
    for line in iter_log_lines(path):
        reader.line(line)
    return reader.facts
