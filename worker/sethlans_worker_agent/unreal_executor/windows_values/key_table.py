# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which keys carry the Windows picture and sound, for Unreal 5.8.4 (#755, UL-PIC-7, UL-PIC-8).

A new engine version needs a new look at its sources: ``WindowsTargetSettings.h``,
``LinuxTargetSettings.h``, ``AudioMixer.cpp``, ``AudioCompressionSettingsUtils.cpp``.

``PASSED`` holds every key whose Windows value is passed when the other
system would use another one. ``default`` is what the engine's code uses when
no config file sets the key.
"""
import math
import re
from dataclasses import dataclass
from typing import Optional

PLATFORM = ''            # ``Key.section``: the system's own platform settings section
NUMBER, BOOL, NAME = 'number', 'bool', 'name'

_CARRIED = re.compile(r'[A-Za-z0-9_.+\-]{1,64}', re.ASCII)   # what may stand in a command-line value
_MAX_NUMBER = 64   # characters; a longer value is compared as text
_LEADING_INT = re.compile(r'\s*[+-]?[0-9]+', re.ASCII)
_LEADING_FLOAT = re.compile(r'\s*[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?', re.ASCII)


@dataclass(frozen=True)
class Key:
    name: str
    kind: str
    default: str = ''
    section: str = PLATFORM
    built_in: str = ''   # a name that stands for "no plugin"
    unset: str = ''      # a value the engine reads as its default


PASSED = (
    Key('bGenerateNaniteFallbackMeshes', BOOL, 'True'),
    Key('r.VRS.EnableSoftware', NUMBER, '0', 'SystemSettings'),
    Key('r.VRS.ContrastAdaptiveShading', NUMBER, '0', 'SystemSettings'),
    Key('PoolSizeVRAMPercentage', NUMBER, '0', 'TextureStreaming'),
    Key('PlatformHeadroomDB', NUMBER, '0', 'Audio'),
    Key('AudioSampleRate', NUMBER, '48000'),
    Key('AudioMaxChannels', NUMBER, '0'),
    Key('AudioCallbackBufferFrameSize', NUMBER, '1024'),
    Key('AudioNumBuffersToEnqueue', NUMBER, '2'),
    Key('AudioNumSourceWorkers', NUMBER, '0'),
    Key('SpatializationPlugin', NAME, built_in='Built-in Spatialization'),
    Key('ReverbPlugin', NAME, built_in='Built-in Reverb'),
    Key('OcclusionPlugin', NAME, built_in='Built-in Occlusion'),
    Key('SourceDataOverridePlugin', NAME),
    Key('ModulationPlugin', NAME),
    Key('CompressionQualityModifier', NUMBER, '1'),
    Key('bResampleForDevice', BOOL, 'False'),
    Key('MaxSampleRate', NUMBER, '48000'),
    Key('HighSampleRate', NUMBER, '32000'),
    Key('MedSampleRate', NUMBER, '24000'),
    Key('LowSampleRate', NUMBER, '12000'),
    Key('MinSampleRate', NUMBER, '8000'),
    Key('AutoStreamingThreshold', NUMBER, '0'),
    Key('CacheSizeKB', NUMBER, '65536', unset='0'),
    Key('MaxChunkSizeOverrideKB', NUMBER, '-1'),
)

# The ray tracing mode, with the older switch that wins when it is there (``PostInitProperties``).
RAY_TRACING_MODE, OLD_RAY_TRACING = 'RayTracingMode', 'bEnableRayTracing'
FULL, INLINE, DISABLED = 'Full', 'Inline', 'Disabled'

# Shader model 6 is used when either list holds the format (``WindowsDynamicRHI.cpp``).
SHADER_FORMATS = ('D3D12TargetedShaderFormats', 'TargetedRHIs')
SM6_FORMAT = 'PCD3D_SM6'

# False turns distance fields off on Windows; no other system has the key.
DISTANCE_FIELDS = 'bEnableDistanceFields'

# Other platform settings of Windows without an effect on a farm render.
IGNORED = ('D3D11TargetedShaderFormats', 'VulkanTargetedShaderFormats', 'DefaultGraphicsRHI', 'Compiler',
           'CompressionOverrides', 'SoundCueCookQualityIndex', 'bTarget32Bit')

KNOWN = frozenset(name.lower() for name in (
    tuple(key.name for key in PASSED if key.section == PLATFORM) + SHADER_FORMATS + IGNORED
    + (RAY_TRACING_MODE, OLD_RAY_TRACING, DISTANCE_FIELDS)))
_SHARED = frozenset((key.section.lower(), key.name.lower()) for key in PASSED if key.section != PLATFORM)


def is_passed(section: str, name: str) -> bool:
    """Whether ``PASSED`` covers this key of a section that both systems read."""
    return (section.lower(), name.lower()) in _SHARED


def can_be_carried(value: str) -> bool:
    return _CARRIED.fullmatch(value) is not None


def to_bool(text: str) -> bool:
    """``FCString::ToBool``: a word, else a whole number other than 0."""
    word = text.lower()
    if word in ('true', 'yes', 'on', 'false', 'no', 'off'):
        return word in ('true', 'yes', 'on')
    return bool(to_int(text))


def to_int(text: str) -> Optional[int]:
    """``FCString::Atoi``: the leading whole number; ``None`` when there is none."""
    found = _LEADING_INT.match(text)
    return int(found.group()) if found and len(found.group()) < 20 else None


def _number(text: str) -> object:
    found = _LEADING_FLOAT.fullmatch(text) if len(text) <= _MAX_NUMBER else None
    value = float(found.group()) if found else math.inf
    return value if math.isfinite(value) else text


def meaning(key: Key, text: str) -> object:
    """What the engine makes of a value, so that ``1`` and ``1.000000`` are the same; ``''`` is "not set"."""
    if key.kind == NAME:
        return '' if text == key.built_in else text
    if text in ('', key.unset):
        text = key.default
    return to_bool(text) if key.kind == BOOL else _number(text)
