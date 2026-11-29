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
"""
import re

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
