# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""One ini file read as Unreal 5.8.4 reads it (#755, UL-PIC-7)."""
import pytest

from sethlans_worker_agent.unreal_executor.ini_text import parse


def _read(text):
    return [tuple(line) for line in parse(text)]


@pytest.mark.parametrize('text, expected', [
    ('[A]\r\nk=v\r\n', [('A', '', 'k', 'v')]),
    ('k=before any section\n[A]\n', []),
    ('[A]\n [B]\nk=v', [('A', '', 'k', 'v')]),                       # a section starts in the first column
    ('[A]  \n  +k = v \n', [('A', '+', 'k', 'v')]),
    ('[A]\n~-k=v\n!k=\n', [('A', '-', 'k', 'v'), ('A', '!', 'k', '')]),
    ('[A]\n;k=v\nno value\nx=1 ; kept\ny=1 // gone', [('A', '', 'x', '1 ; kept'), ('A', '', 'y', '1')]),
    ('[A]\nu="http://x" tail\n', [('A', '', 'u', 'http://x')]),       # // inside quotes is no comment
    ('[A]\nk="a\\"b\\x41\\101\\u0042\\n\\q"', [('A', '', 'k', 'a"bAAB\n\\q')]),
    ('[A]\nk="\\x0000000000141"', [('A', '', 'k', '\u0141')]),            # any number of digits, 16 bits are kept
    ('[A]\nk="\\x12345678 \\x' + 'f' * 17 + '"', [('A', '', 'k', '\u5678 \uffff')]),
    ('[A]\nk="\\u00414 \\U000000414 \\xz"', [('A', '', 'k', 'A4 A4 \\xz')]),
    ('[A]\nk=one\\\r\ntwo\nm=3', [('A', '', 'k', 'one two'), ('A', '', 'm', '3')]),
    ('[A]\nk={a\nb\n}c\nm=3', [('A', '', 'k', 'a b c'), ('A', '', 'm', '3')]),
    ('[Sys\\\ntem]\nk=v', [('Sys tem', '', 'k', 'v')]),
    ('[A]\nk="{" \nm=}', [('A', '', 'k', '{'), ('A', '', 'm', '}')]),
    ('[A]\nk=a=b\n', [('A', '', 'k', 'a=b')]),
    ('[A]\nk=v\x00\nm=3', [('A', '', 'k', 'v')]),
])
def test_lines_are_read_by_the_engines_rules(text, expected):
    """UL-PIC-7: comments, quotes, joined lines and command characters follow ConfigCacheIni.cpp and Parse.cpp."""
    assert _read(text) == expected
