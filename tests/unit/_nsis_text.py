# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Read the Windows installer scripts the way the static NSIS tests need them.

makensis is not on every development machine, so the tests read the
script text. :func:`expand_macros` puts each no-argument ``!macro`` body
in place of its ``!insertmacro`` line, so a check on a function or section
sees the commands the installer really runs there; :func:`expand_defines`
does the same for the scripts' own ``!define`` values.
:func:`installer_sources` and :func:`installer_text` give the test modules
one shared reading of ``sethlans.nsi`` and its includes.
"""
import re
from functools import lru_cache
from pathlib import Path

WINDOWS_DIR = Path(__file__).resolve().parents[2] / "packaging" / "windows"
NSI_PATH = WINDOWS_DIR / "sethlans.nsi"
INCLUDES = ("installer_helpers.nsh", "unattended_setup.nsh", "install_dir.nsh", "remove_data.nsh", "login_start.nsh",
            "graphics_timeout.nsh")

_MACRO = re.compile(r"^!macro[ \t]+(\w+)[ \t]*\n(.*?)^!macroend\b", re.DOTALL | re.MULTILINE)
_INSERT = re.compile(r"^[ \t]*!insertmacro[ \t]+(\w+)[ \t]*$", re.MULTILINE)


def expand_macros(text: str) -> str:
    macros = dict(_MACRO.findall(text))
    return _INSERT.sub(lambda m: macros.get(m.group(1), m.group(0)).rstrip("\n"), text)


def expand_defines(text: str) -> str:
    defines = dict(re.findall(r'^!define\s+(\w+)\s+"([^"]*)"', text, re.MULTILINE))
    return re.sub(r"\$\{(\w+)\}", lambda m: defines.get(m.group(1), m.group(0)), text)


def block(text: str, start: str, end: str) -> str:
    """The text between the line starting ``start`` and the next line starting ``end``."""
    pattern = re.escape(start) + r"(?=\s)(.*?)^" + re.escape(end) + r"\b"
    match = re.search(pattern, text, re.DOTALL | re.MULTILINE)
    assert match, f"Expected a block starting {start!r}"
    return match.group(1)


@lru_cache(maxsize=1)
def installer_sources() -> str:
    """sethlans.nsi, then the includes that hold its helpers, setup and other separate parts."""
    raw = NSI_PATH.read_text(encoding="utf-8")
    texts = [raw]
    for name in INCLUDES:
        assert f'!include "{name}"' in raw, f"sethlans.nsi does not include {name}"
        texts.append((WINDOWS_DIR / name).read_text(encoding="utf-8"))
    return "\n".join(texts)


@lru_cache(maxsize=1)
def installer_text() -> str:
    """:func:`installer_sources` with its no-argument macros and its defines expanded."""
    return expand_defines(expand_macros(installer_sources()))
