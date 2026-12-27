# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Project text that could fake UE's D3D12 adapter log lines (card selection
FR-CU-3).

UE echoes ini values into its log (``LogConfig: Set CVar [[...]]``) and
quoted ini values unescape ``\\n``, so a project ini can write a whole line
``LogD3D12RHI: Chosen D3D12 Adapter Id = 7`` before the real one. No real
project needs the text ``D3D12 Adapter`` in its config, so a project whose
``*.ini`` files, ``.uproject`` or ``.uplugin`` files contain it is refused (any
case; a JSON file also after decoding, an ini file also in every section, key and
value Unreal reads from it, ``ini_text``, #771)
before every launch, through the Zen/DDC guard's scan
(``zen_guard.scan_project_config``). Overlay files are in the working copy
and count the same. The refusal is a job failure naming the file; it is not
an adapter mismatch and never disables Unreal.

Where Unreal uses Vulkan, the texts of its Vulkan log lines are refused the
same way (``vulkan_log.MARKER_TEXT``, UL-CARD-4). A system that is given the
project's Windows values also reads the log for the picture and the sound: there
the lines of ``forged_lines`` are refused too, and every text is looked for in
what Unreal makes of a file as well, not only in the file. That takes time, so
``too_much`` refuses a project with more such files than ``windows_values`` reads;
elsewhere only one with more than ``MAX_TOTAL_BYTES`` of them.
Windows renders projects that are refused there, so ``kind`` makes such a refusal
this computer's, and the job goes to another one.
"""
import json
import re
from pathlib import Path
from typing import Callable, Iterable, Iterator, Mapping, Optional

from sethlans_worker_agent.unreal_executor import system_table
from sethlans_worker_agent.unreal_executor.outcomes import PROJECT, REFUSED
from sethlans_worker_agent.unreal_executor.vulkan_log import MARKER_TEXT as VULKAN_TEXT
from sethlans_worker_agent.unreal_executor.windows_values import file_tree, forged_lines

# UE's ini reader turns a backslash + line break (and any line break inside {...}) into one space before
# parsing, so whitespace and backslashes between the words count as the space (security review).
_MARKER_TEXT = re.compile(r'd3d12[\s\\]*adapter', re.IGNORECASE)
# Unreal can only read the text out of an ini file that does not hold it plainly when a quoted value may have an escaped
# character, or when the words stand together but for escaped white space, both once the braces, which Unreal drops, are
# out of the way. Anything else needs no parsing.
_NUMERIC_ESCAPE = re.compile(r'\\(?:[xu][0-9a-f]|[0-7])', re.IGNORECASE)
_NEARLY = re.compile(r'd3d12(?:\\[tnr]|[\s\\])*adapter', re.IGNORECASE)
MAX_TOTAL_BYTES = 64 * 1024 * 1024   # of one project's ini and JSON files, where ``windows_values`` does not read them
JSON_SUFFIXES = ('.uproject', '.uplugin')


def kind() -> str:
    """Whose fault a text found here is: where more is looked for than on Windows, this computer's."""
    return REFUSED if system_table.current().needs_windows_values else PROJECT


def _message(relpath: str, text: str = "the text 'D3D12 Adapter'") -> str:
    return (f"Project file {relpath} contains {text}, which could fake Unreal's graphics card log "
            "lines; farm renders refuse it.")


def _check(texts: Iterable[str], relpath: str) -> str:
    record = system_table.current()
    for text in texts:
        if _MARKER_TEXT.search(text):
            return _message(relpath)
        if record.vulkan_cards and VULKAN_TEXT.search(text):
            return _message(relpath, "a text of Unreal's Vulkan log ('LogVulkanRHI:' or a device choice)")
        forged = forged_lines.check(text, relpath) if record.needs_windows_values else ''
        if forged:
            return forged
    return ''


def _ini_strings(text: str) -> Iterator[str]:
    """The text, then each section, key and value Unreal reads from it when the marker could only be there."""
    yield text
    plain = text.replace('{', '').replace('}', '')
    if _NUMERIC_ESCAPE.search(plain) or _NEARLY.search(plain):
        yield from forged_lines.parsed_strings(text)


def check_text(text: str, relpath: str) -> str:
    """The refusal message when ``text`` (a decoded ini file) contains the marker, else ''."""
    parsed = system_table.current().needs_windows_values
    return _check(forged_lines.ini_strings(text) if parsed else _ini_strings(text), relpath)


def _strings(value) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def check_json_text(text: str, relpath: str) -> str:
    """The same for a ``.uproject`` or ``.uplugin``: its text, and every key and string of the decoded JSON."""
    if system_table.current().needs_windows_values:
        return _check(forged_lines.json_strings(text), relpath)
    found = _check((text,), relpath)
    if found:
        return found
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return ''  # UE cannot load it either; the raw text was checked
    return _check(_strings(data), relpath)


def too_much(files: Mapping[str, object]) -> str:
    """The refusal of a project whose ``*.ini`` and JSON files (``files``: relpath -> stat) are too many or too large."""
    sizes = [found.st_size for rel, found in files.items() if rel.lower().endswith(('.ini', *JSON_SUFFIXES))]
    if system_table.current().needs_windows_values:
        above = len(sizes) > file_tree.MAX_FILES or sum(sizes) > file_tree.MAX_TOTAL_BYTES
    else:
        above = sum(sizes) > MAX_TOTAL_BYTES
    return file_tree.TOO_MUCH if above else ''


def check_json_files(project_dir: Path, files, read: Callable[[Path, str], tuple], max_bytes: int) -> Optional[str]:
    """The first refusal over the ``.uproject``/``.uplugin`` files (``files``: relpath -> stat); ``read`` is the
    guard's reader (UTF-8, or UTF-16 with a BOM; fails closed)."""
    for rel in sorted(rel for rel in files if rel.lower().endswith(JSON_SUFFIXES)):
        if files[rel].st_size > max_bytes:
            return f"Project file {rel} is too large to check."
        text, error = read(project_dir.joinpath(*rel.split('/')), rel)
        if error:
            return error
        found = check_json_text(text, rel)
        if found:
            return found
    return None
