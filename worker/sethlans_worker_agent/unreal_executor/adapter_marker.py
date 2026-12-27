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
``*.ini`` files, ``.uproject`` or ``.uplugin`` files contain it (any case;
JSON files also after decoding, so ``\\u`` escapes cannot hide it) is refused
before every launch, through the Zen/DDC guard's scan
(``zen_guard.scan_project_config``). Overlay files are in the working copy
and count the same. The refusal is a job failure naming the file; it is not
an adapter mismatch and never disables Unreal.

Where Unreal uses Vulkan, the texts of its Vulkan log lines are refused the
same way (``vulkan_log.MARKER_TEXT``, UL-CARD-4).
"""
import json
import re
from pathlib import Path
from typing import Callable, Iterable, Iterator, Optional

from sethlans_worker_agent.unreal_executor import system_table
from sethlans_worker_agent.unreal_executor.vulkan_log import MARKER_TEXT as VULKAN_TEXT

# UE's ini reader turns a backslash + line break (and any line break inside {...}) into one space before
# parsing, so whitespace and backslashes between the words count as the space (security review).
_MARKER_TEXT = re.compile(r'd3d12[\s\\]*adapter', re.IGNORECASE)
JSON_SUFFIXES = ('.uproject', '.uplugin')


def _message(relpath: str, text: str = "the text 'D3D12 Adapter'") -> str:
    return (f"Project file {relpath} contains {text}, which could fake Unreal's graphics card log "
            "lines; farm renders refuse it.")


def _check(texts: Iterable[str], relpath: str) -> str:
    vulkan = system_table.current().vulkan_cards
    for text in texts:
        if _MARKER_TEXT.search(text):
            return _message(relpath)
        if vulkan and VULKAN_TEXT.search(text):
            return _message(relpath, "a text of Unreal's Vulkan log ('LogVulkanRHI:' or a device choice)")
    return ''


def check_text(text: str, relpath: str) -> str:
    """The refusal message when ``text`` (a decoded project file) contains the marker, else ''."""
    return _check((text,), relpath)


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
    """As ``check_text``, and over every key and string of the decoded JSON."""
    found = check_text(text, relpath)
    if found:
        return found
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return ''  # UE cannot load it either; the raw text was checked
    return _check(_strings(data), relpath)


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
