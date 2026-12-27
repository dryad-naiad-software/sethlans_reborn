# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Project text that could fake the log lines the checks read (#755).

Unreal repeats ini values in its log, and a quoted value may hold a line
break, so a project file could write a whole line such as
``LogRendererCore: Ray tracing is enabled``. The log category must stand in
front, as in the log: the same words without it are ordinary English. A
comment that holds a whole log line counts too. ``check_ini`` and ``check_json`` return the refusal for one decoded
project file, or ``''``. They look at the raw text and at what Unreal makes
of it: every section, key and value after quotes, escapes, braces and joined
lines, and every decoded JSON string. Case, white space and backslashes do
not matter (a joined line leaves such a gap).

The project's own code can always print what it likes; that only spoils the
project's own picture and is accepted.
"""
import re
from typing import Iterator

from sethlans_worker_agent.unreal_executor import ini_text
from sethlans_worker_agent.unreal_executor.windows_values import descriptors
from sethlans_worker_agent.unreal_executor.windows_values.wording import say

# (category, start of the text) of each line of ``log_lines`` that says all is well, or that a missing line is no fault.
PROJECT_MUST_NOT_CONTAIN = (
    ('LogVulkanRHI', 'Vulkan RHI ShaderPlatform for SM6'),
    ('LogCsvProfiler', 'Metadata set : rhifeaturelevel'),
    ('LogRendererCore', 'Ray tracing is'),
    ('LogRendererCore', 'Ray tracing shaders are'),
    ('LogAudio', 'Audio Spatialization Plugin'),
    ('LogAudio', 'Audio Reverb Plugin'),
    ('LogAudio', 'Audio Occlusion Plugin'),
    ('LogAudio', 'Audio Modulation Plugin'),
    ('LogAudio', 'Audio Source Data Override Plugin'),
)
MESSAGE = ("Project file {rel} contains the text '{text}', which could fake a line of Unreal's log; farm renders refuse "
           "it.")

_GAP = r'[\s\\]*'
_COLON = f'{_GAP}:{_GAP}'


def _words(text: str) -> str:
    return _GAP.join(map(re.escape, text.split()))


# "LogX: text" or "LogX: Display: text"; ordinary words without the category are no fault
_FORGED = re.compile('|'.join(f"({category}{_COLON}(?:[a-z]{{1,20}}{_COLON})?{_words(text)})"
                              for category, text in PROJECT_MUST_NOT_CONTAIN), re.IGNORECASE)


def _ini_strings(text: str) -> Iterator[str]:
    yield text
    if '\\' in text or '{' in text:   # without them every parsed string stands in the raw text as it is
        for line in ini_text.parse(text):
            yield from (line.section, line.key, line.value)


def _json_strings(text: str) -> Iterator[str]:
    yield text
    try:
        pending = [descriptors.decode(text, pairs=list)]
    except (ValueError, RecursionError):
        return   # Unreal cannot load it either
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, (list, tuple)):
            pending.extend(item)


def _refusal(strings: Iterator[str], rel: str) -> str:
    found = next(filter(None, map(_FORGED.search, strings)), None)
    return say(MESSAGE, rel=rel, text=': '.join(PROJECT_MUST_NOT_CONTAIN[found.lastindex - 1])) if found else ''


def check_ini(text: str, rel: str) -> str:
    return _refusal(_ini_strings(text), rel)


def check_json(text: str, rel: str) -> str:
    """For ``.uproject`` and ``.uplugin`` files."""
    return _refusal(_json_strings(text), rel)
