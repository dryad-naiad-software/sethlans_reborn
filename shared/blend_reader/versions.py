# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender version text and comparison (Blender scenes SC-RD-6, SC-RD-8,
SC-UP-6).

``version_text`` turns a file version number into Blender's own style:
``277`` is ``"2.77"`` and ``270`` is ``"2.70"`` below 3.0; ``306`` is
``"3.6"``, ``405`` ``"4.5"`` and ``500`` ``"5.0"`` from 3.0 on.
``is_newer`` compares two such texts (or a release such as ``"4.5.16"``)
by major and minor.
"""
import re
from typing import Optional, Tuple

_VERSION = re.compile(r'(\d+)\.(\d+)')


def version_text(number: Optional[int]) -> Optional[str]:
    """``"major.minor"`` of a file version number; ``None`` when not positive."""
    if not isinstance(number, int) or number <= 0:
        return None
    major, minor = divmod(number, 100)
    return f"{major}.{minor:02d}" if major < 3 else f"{major}.{minor}"


def parse_version(text: Optional[str]) -> Optional[Tuple[int, int]]:
    """``(major, minor)`` of ``"4.5"``, ``"4.5.16"`` or ``"2.77"``; ``None`` otherwise."""
    if not isinstance(text, str):
        return None
    match = _VERSION.match(text.strip())
    return (int(match.group(1)), int(match.group(2))) if match else None


def is_newer(version: Optional[str], than: Optional[str]) -> bool:
    """``True`` only when both parse and ``version`` is newer than ``than``."""
    left, right = parse_version(version), parse_version(than)
    return left is not None and right is not None and left > right
