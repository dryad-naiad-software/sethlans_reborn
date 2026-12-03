# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A folder link for the Blender scenes tests: a symbolic link, else on
Windows a junction (no special right needed). Not a test module.
"""
import os
import sys

import pytest


def folder_link(target, link):
    """Make ``link`` point at the folder ``target``; skip the test when neither kind can be made."""
    try:
        os.symlink(target, link, target_is_directory=True)
        return
    except OSError:
        if sys.platform != 'win32':
            pytest.skip('this account cannot make links')
    import _winapi
    _winapi.CreateJunction(str(target), str(link))
