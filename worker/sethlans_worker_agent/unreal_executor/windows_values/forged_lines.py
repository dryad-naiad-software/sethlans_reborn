# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Project text that could fake the log lines the checks read (#755).

Unreal repeats ini values in its log, and a quoted value may hold a line
break, so a project file could write a whole line such as
``LogRendererCore: Ray tracing is enabled``. The log category must stand in
front, as in the log: the same words without it are ordinary English. A
comment that holds a whole log line counts too. ``ini_strings`` and
``json_strings`` give what must be looked at in one decoded project file: the
raw text and what Unreal makes of it, so every section, key and value after
quotes, escapes, braces and joined lines, and every decoded JSON string.
``check`` returns the refusal for one such string, or ``''``. Case, white space
and backslashes do not matter (a joined line leaves such a gap).
``adapter_marker`` runs both over the files, beside its own texts.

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


def parsed_strings(text: str) -> Iterator[str]:
    """What Unreal makes of an ini file: every section once, every key and value."""
    section = None
    for line in ini_text.parse(text):
        if line.section is not section:
            section = line.section
            yield section
        yield from (line.key, line.value)


def ini_strings(text: str) -> Iterator[str]:
    """An ini file's text, then what Unreal makes of it."""
    yield text
    if '\\' in text or '{' in text:   # without them every parsed string stands in the raw text as it is
        yield from parsed_strings(text)


def json_strings(text: str) -> Iterator[str]:
    """The same for a ``.uproject`` or ``.uplugin`` file: every decoded name and string."""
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


def check(text: str, rel: str) -> str:
    """The refusal for one of a file's strings, or ``''``."""
    found = _FORGED.search(text)
    return say(MESSAGE, rel=rel, text=': '.join(PROJECT_MUST_NOT_CONTAIN[found.lastindex - 1])) if found else ''
