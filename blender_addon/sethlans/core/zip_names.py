# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager's name rules for scene zip entries, for the zip the add-on
makes (BA-ZIP-3).

The manager refuses a whole zip when one entry name breaks its rules, so
the add-on checks each name first and leaves a breaking file out (listed
under PF-W2 with the reason).  The add-on ships only its own folder and
uses the standard library only, so the rules are written out here; a unit
test checks that they agree with the manager's, name by name.

``name_problem(relpath)`` takes a ``/``-separated relative path and returns
the reason it breaks a rule, or ``None``.  A component must not:

- be empty, ``.`` or ``..``;
- hold a control character or one of ``<>:"|?*``;
- be a Windows device name (``CON``, ``NUL``, ``COM1`` ... with or without
  an extension);
- end in a space or a dot, or be over 255 characters;
- look like an 8.3 short name (``~`` and a digit).

``fold_key(relpath)`` is the manager's case-insensitive identity of a name
(Unicode NFC, then a per-character upper case that keeps the length), used
to leave out a second name that would count as a duplicate.
"""

import re
import unicodedata

MAX_COMPONENT = 255
_FORBIDDEN = frozenset('<>:"|?*')
_SHORT_NAME = re.compile(r'~\d')
_DRIVE = re.compile(r'^[A-Za-z]:')
_RESERVED = frozenset(
    {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'}
    | {f'COM{n}' for n in '123456789¹²³'}
    | {f'LPT{n}' for n in '123456789¹²³'}
)

EMPTY_TEXT = "an empty, '.' or '..' name part"
CONTROL_TEXT = "a control character in the name"
FORBIDDEN_TEXT = 'one of <>:"|?* in the name'
RESERVED_TEXT = "a Windows device name"
TRAILING_TEXT = "a name part that ends in a space or a dot"
LONG_TEXT = f"a name part over {MAX_COMPONENT} characters"
SHORT_TEXT = "a name part that looks like a Windows short name (~1)"
ABSOLUTE_TEXT = "an absolute name"


def _is_reserved(component):
    stem = component.split('.', 1)[0].rstrip(' ')
    return stem.upper() in _RESERVED


def component_problem(component):
    """Why one name part breaks a rule, or ``None``."""
    if component in ('', '.', '..'):
        return EMPTY_TEXT
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in component):
        return CONTROL_TEXT
    if any(ch in _FORBIDDEN for ch in component):
        return FORBIDDEN_TEXT
    if _is_reserved(component):
        return RESERVED_TEXT
    if component.endswith((' ', '.')):
        return TRAILING_TEXT
    if len(component) > MAX_COMPONENT:
        return LONG_TEXT
    if _SHORT_NAME.search(component):
        return SHORT_TEXT
    return None


def name_problem(relpath):
    """Why the ``/``-separated ``relpath`` breaks a rule, or ``None`` when the manager takes it."""
    if not relpath or '\x00' in relpath:
        return EMPTY_TEXT if not relpath else CONTROL_TEXT
    text = relpath.replace('\\', '/')
    if text.startswith('/') or _DRIVE.match(text):
        return ABSOLUTE_TEXT
    for component in text.split('/'):
        problem = component_problem(component)
        if problem:
            return problem
    return None


def _fold_component(part):
    """Per-character upper case that keeps the length (``ß`` stays ``ß``), as NTFS compares."""
    out = []
    for ch in part:
        upper = ch.upper()
        out.append(upper if len(upper) == 1 else ch)
    return ''.join(out)


def fold_key(relpath):
    """The case-insensitive identity of ``relpath``: NFC, then a fold per part."""
    return tuple(_fold_component(part) for part in unicodedata.normalize('NFC', relpath).split('/'))
