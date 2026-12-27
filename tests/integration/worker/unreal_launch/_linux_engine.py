# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Stand-ins for Unreal's Linux programs: copies of the running Python under Unreal's names (no Unreal)."""
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

import pytest

from sethlans_worker_agent.unreal_executor import process_runner
from tests._unreal_system import LINUX, pin_system

EDITOR, SHADER_WORKER, CRASH_REPORTER = 'UnrealEditor-Cmd', 'ShaderCompileWorker', 'CrashReportClient'
IDLE = 'import time; time.sleep(120)'
# argv: the log, the output file, the farm's cache folder. Shader worker: a process group of its own. Crash reporter:
# the same and started twice removed, so its parent has ended.
EDITOR_CODE = f'''
import os, subprocess, sys, time
here = os.path.dirname(sys.executable)
quiet = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
subprocess.Popen([os.path.join(here, {SHADER_WORKER!r}), '-c', {IDLE!r}], process_group=0, **quiet)
if os.fork() == 0:
    subprocess.Popen([os.path.join(here, {CRASH_REPORTER!r}), '-c', {IDLE!r}], process_group=0, **quiet)
    os._exit(0)
os.wait()
open(sys.argv[2], 'w').write('frame')
with open(sys.argv[1], 'a') as log:
    log.write('LogInit: Display: Engine is initialized.\\n')
time.sleep(120)
'''


def stand_in_rules(monkeypatch) -> None:
    """The Linux rules, for a start of ``engine``'s programs by the real process runner."""
    pin_system(monkeypatch, LINUX)
    # A copy of Python needs PYTHONHOME and LD_LIBRARY_PATH; the runner refuses both, and every other variable that is
    # not the farm's, to an Unreal on Linux. That check has its own tests.
    monkeypatch.setattr(process_runner.user_state, 'check_isolated_env', lambda *args, **kwargs: None)


def python_env() -> dict:
    """What a copy of the interpreter needs to run from another folder."""
    libraries = os.pathsep.join(filter(None, (sysconfig.get_config_var('LIBDIR'), os.environ.get('LD_LIBRARY_PATH'))))
    env = dict(os.environ, PYTHONHOME=os.pathsep.join((sys.base_prefix, sys.base_exec_prefix)),
               LD_LIBRARY_PATH=libraries)
    env.pop('PYTHONPATH', None)
    return env


def engine(root: Path, *names: str) -> Path:
    """A folder ``root`` with ``names`` in its Linux binaries folder; skips when a copy of Python does not run."""
    binaries = root / 'Engine' / 'Binaries' / 'Linux'
    binaries.mkdir(parents=True)
    source = os.path.realpath(sys.executable)
    for name in names:
        shutil.copy(source, binaries / name)
    probe = subprocess.run([str(binaries / names[0]), '-c', 'import subprocess'], env=python_env(),
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    if probe.returncode:
        pytest.skip(f"a copy of this Python does not run: {probe.stderr[-200:]!r}")
    return binaries
