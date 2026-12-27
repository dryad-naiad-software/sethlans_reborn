# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One ini file as Unreal reads it (#755).

``decode_ini(data)`` gives a file's text, and fails on what is no text.
``parse(text)`` follows ``FillFileFromBuffer`` and ``ParseLineExtended``
(``ConfigCacheIni.cpp``, ``Parse.cpp``, 5.8.4):

* a line ends at CR or LF; a backslash before the line end, and every line
  end inside ``{...}``, become one space, and unquoted braces are dropped;
* ``//`` outside quotes hides the rest of the line; ``;`` is a comment only
  as the first character;
* ``[Section]`` counts only from the first column; what stands before the
  first section is ignored;
* the key is the text before the first ``=``, after an optional ``~`` and one
  command character (``+ - . ! ^ @ *``); a value that starts with a quote is
  a quoted string.

A section name above ``MAX_SECTION`` characters raises ``SectionTooLong``: every
key of the section carries it, and no real one comes near.
"""
import re
from functools import lru_cache
from typing import Iterator, NamedTuple, Tuple

COMMANDS = '+-.!^@*'
MAX_SECTION = 4096
_BREAK = re.compile(r'[\r\n]')
_NOT_BREAK = re.compile(r'[^\r\n]')
_OCTAL = re.compile(r'[0-7]{1,3}')
_HEX = {'x': re.compile(r'[0-9a-fA-F]+'), 'u': re.compile(r'[0-9a-fA-F]{1,4}'), 'U': re.compile(r'[0-9a-fA-F]{1,8}')}
_MAX_LONG = 2 ** 63 - 1   # a longer number ends up here before 16 bits of it are kept
_SIMPLE = {'\\': '\\', '"': '"', "'": "'", 'n': '\n', 'r': '\r', 't': '\t'}


class SectionTooLong(ValueError):
    """An ini file with a section name nobody checks."""


def section_name(name: str) -> str:
    if len(name) > MAX_SECTION:
        raise SectionTooLong
    return name


@lru_cache(maxsize=64)
def folded(section: str) -> str:
    """A section name in lower case: one string for all its keys, because every one of them asks."""
    return section.lower()


def decode_ini(data: bytes) -> str:
    """UTF-8 (optional BOM) or BOM-marked UTF-16; raises ``UnicodeDecodeError``."""
    if data.startswith((b'\xff\xfe', b'\xfe\xff')):
        return data.decode('utf-16')
    return data.decode('utf-8-sig')


class IniLine(NamedTuple):
    section: str
    command: str   # '' (set) or one of COMMANDS
    key: str
    value: str


def _joined(text: str, pos: int) -> Tuple[str, int]:
    """One logical line from ``pos`` with Unreal's comment, brace and backslash rules, and where it ended."""
    out, depth, quoted, hidden, end = [], 0, False, False, len(text)
    while pos < end and (depth > 0 or text[pos] not in '\r\n'):
        char, following = text[pos], text[pos + 1:pos + 2]
        if not quoted and char == '/' and following == '/':
            hidden = True
        if char == '\\' and following in ('\r', '\n') or depth > 0 and char in '\r\n':
            pos += 1 if char == '\\' else 0
            pos += 2 if text[pos:pos + 2] in ('\r\n', '\n\r') else 1
            out.append(' ')
        elif not quoted and char == '{':
            depth, pos = depth + 1, pos + 1
        elif not quoted and char == '}' and depth > 0:
            depth, pos = depth - 1, pos + 1
        elif quoted and not hidden and char == '\\' and following in ('"', '\\'):
            out.append(char + following)
            pos += 2
        else:
            quoted ^= char == '"'
            if not hidden:
                out.append(char)
            pos += 1
    return ''.join(out), pos


def _lines(text: str) -> Iterator[str]:
    pos = 0
    while True:
        start = _NOT_BREAK.search(text, pos)
        if start is None:
            return
        stop = _BREAK.search(text, start.start())
        raw = text[start.start():stop.start() if stop else len(text)]
        if '//' in raw or '{' in raw or raw.endswith('\\'):
            line, pos = _joined(text, start.start())
        else:
            line, pos = raw, start.start() + len(raw)
        yield line


def _code_point(value: str, pos: int) -> Tuple[str, int]:
    """The character of a numeric escape at ``pos`` (after the backslash); ``''`` when there is none."""
    letter = value[pos]
    if letter in '01234567':
        digits = _OCTAL.match(value, pos).group()
        return chr(int(digits, 8)), pos + len(digits)
    found = _HEX[letter].match(value, pos + 1) if letter in _HEX else None
    if found is None:
        return '', pos
    number = int(found.group(), 16)
    if letter == 'x':
        number = min(number, _MAX_LONG) & 0xFFFF
    return chr(number) if number <= 0x10FFFF else '\ufffd', found.end()


def _unquoted(value: str) -> str:
    """The content of a value that starts with a quote (``FParse::QuotedString``); the rest of the line is dropped."""
    out, pos = [], 1
    while pos < len(value) and value[pos] != '"':
        if value[pos] != '\\' or pos + 1 >= len(value):
            out.append(value[pos])
            pos += 1
            continue
        pos += 1
        if value[pos] in _SIMPLE:
            out.append(_SIMPLE[value[pos]])
            pos += 1
            continue
        char, after = _code_point(value, pos)
        out.append(char or '\\' + value[pos])
        pos = after if char else pos + 1
    return ''.join(out)


def _entry(section: str, line: str) -> IniLine:
    key, _, value = line.partition('=')
    key = key.lstrip()
    if key.startswith('~'):
        key = key[1:]
    command = key[:1] if key[:1] and key[0] in COMMANDS else ''
    value = value.strip()
    return IniLine(section, command, key[len(command):].rstrip(), _unquoted(value) if value.startswith('"') else value)


def parse(text: str) -> Iterator[IniLine]:
    """Every key line of an ini file, in order; the lines of one section share one ``section`` string."""
    section = None
    for line in _lines(text.partition('\x00')[0]):  # Unreal stops at a NUL
        line = line.rstrip()
        if line.startswith('[') and line.endswith(']'):
            section = section_name(line[1:-1])
        elif section is not None and '=' in line and not line.startswith(';'):
            yield _entry(section, line)
