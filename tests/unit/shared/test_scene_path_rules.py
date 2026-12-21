# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one text rule for scene paths (UR-SC-3, UR-SC-4): the table."""
import pytest

from shared.scene_path_rules import lexical_parts

INSIDE = [('//a.png', ()), ('//a/b.png', ()), ('//a\\b.png', ()), ('//./a.png', ()), ('//a/../b.png', ()),
          ('//', ()), ('//../x.png', ('sub',))]
OUTSIDE = ['C:\\x.png', 'c:/x.png', '/x.png', '\\x.png', '\\\\host\\x.png', '\\\\?\\C:\\x.png', '\\\\.\\pipe\\x',
           '//C:\\x.png', '///x.png', '//\\x.png', 'http://x/a.png', '..\\x.png', 'a/b.png', '//../x.png',
           '//a/../../x.png', '//...//x.png', '//a\x00b.png', '//a\nb.png', '//a:b.png']


@pytest.mark.parametrize('path, base', INSIDE)
def test_an_inside_path_resolves_lexically(path, base):
    """UR-SC-3/4: ``//`` paths that stay below the root give their parts, with no file system call."""
    assert isinstance(lexical_parts(path, base), tuple)


@pytest.mark.parametrize('path', OUTSIDE)
def test_an_outside_path_is_refused_by_text(path):
    """UR-SC-3/4: absolute, UNC, device, drive, scheme, non-``//`` and climbing paths raise ``ValueError``."""
    with pytest.raises(ValueError):
        lexical_parts(path, ())
