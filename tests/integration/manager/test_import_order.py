# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Import order of the modules that once formed an import loop (#630).

In a full run another test has imported the views first, which hides a
loop, so each module is imported first in a fresh interpreter.  The
interpreters run at the same time.
"""

import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]
MODULES = (
    'workers.services.animation_delete',
    'workers.services.animation_video_writes',
    'workers.services.project_delete',
)
DRIVER = 'import django, importlib, sys; django.setup(); importlib.import_module(sys.argv[1])'


def test_each_module_can_be_imported_first(tmp_path):
    """#630: none of these raises ImportError when it is the first one imported."""
    env = dict(os.environ, PYTHONPATH=os.pathsep.join([str(REPO_ROOT / 'manager'), str(REPO_ROOT)]),
               SETHLANS_MANAGER_DATA_DIR=str(tmp_path / 'data'))
    children = {
        module: subprocess.Popen(
            [sys.executable, '-c', DRIVER, module], env=env, cwd=REPO_ROOT,
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True,
        )
        for module in MODULES
    }
    failed = {}
    try:
        for module, child in children.items():
            _, errors = child.communicate(timeout=60)
            if child.returncode:
                failed[module] = errors.strip().splitlines()[-1:]
    finally:
        for child in children.values():
            if child.poll() is None:
                child.kill()
                child.communicate()
    assert not failed
