# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Unit tests for ``shared.hostnames.clean_hostname`` (worker management WM-NM-2)."""

import re

import pytest

from shared.hostnames import clean_hostname

# The manager's HOSTNAME_RE (manager/workers/serializers_enrollment.py), copied: the manager is not imported here.
MANAGER_HOSTNAME_RE = re.compile(r"[A-Za-z0-9._-]{1,253}")


@pytest.mark.parametrize("raw, expected", [
    ("render-node.lan", "render-node.lan"),
    ("my computer", "my-computer"),
    ("höst", "h-st"),
    ("サーバ", "---"),
    ("a/b\\c\n", "a-b-c-"),
    ("", "worker"),
    ("a" * 300, "a" * 253),
    ("é" * 300, "-" * 253),
], ids=["clean", "space", "non-ascii", "cjk", "separators", "empty", "long", "long-non-ascii"])
def test_clean_hostname(raw, expected):
    """WM-NM-2: bad characters become '-', the result is cut to 253, empty becomes 'worker'."""
    assert clean_hostname(raw) == expected


@pytest.mark.parametrize("raw", [None, 7, b"host"])
def test_non_text_becomes_the_fallback(raw):
    """WM-NM-2: a value that is not text gives 'worker', never an exception."""
    assert clean_hostname(raw) == "worker"


def test_output_always_matches_the_manager_rule():
    """WM-NM-2: every sample, however odd, comes out as something the manager's HOSTNAME_RE accepts."""
    samples = ["", " ", "\x00", "a b", "über", "\U0001f600", "x" * 1000, "...", "-", "A.b_C-9", "tab\t", "١٢"]
    samples += [chr(code) * 3 for code in range(0, 600, 7)]
    for raw in samples:
        assert MANAGER_HOSTNAME_RE.fullmatch(clean_hostname(raw)), repr(raw)
