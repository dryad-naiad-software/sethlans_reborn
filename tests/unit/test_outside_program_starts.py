# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every place that starts an outside program gives it an environment without our bundle's libraries (#831, #832)."""
import ast
import io
import os
import re
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from shared.caddy_supervisor import process as caddy_process
from shared.tray import menu_manager_helpers
from tests.unit._packed_program import packed_linux  # noqa: F401 - fixture
from workers import video_ffmpeg_run
from workers.services.parts_check import ffmpeg

REPO = Path(__file__).resolve().parents[2]


# ---- the start places --------------------------------------------------

def _system_ffmpeg(argv, env=None, **_kwargs):
    """The system's FFmpeg: it cannot start with a bundle's older C++ library (exit code 1)."""
    folders = (os.environ if env is None else env).get('LD_LIBRARY_PATH', '').split(os.pathsep)
    broken = any(Path(folder).name == '_internal' for folder in folders)
    return subprocess.CompletedProcess(argv, 1 if broken else 0, stdout='ffmpeg version 8.0.1\n', stderr='')


def test_the_packed_manager_accepts_the_systems_ffmpeg(packed_linux, monkeypatch):  # noqa: F811
    """#831: the FFmpeg on the PATH was refused and another one downloaded."""
    monkeypatch.setattr(ffmpeg.shutil, 'which', lambda _name: '/usr/bin/ffmpeg')
    monkeypatch.setattr(subprocess, 'run', _system_ffmpeg)
    status = ffmpeg._check_path_lookup()
    assert status is not None and (status.status, status.source, status.version) == ('ready', 'system', '8')


@pytest.mark.skipif(os.name != 'posix', reason='needs a shell script as a program')
def test_a_real_program_starts_without_the_bundles_folder(packed_linux, monkeypatch, tmp_path):  # noqa: F811
    """#831: the same with a real process."""
    program = tmp_path / 'ffmpeg'
    program.write_text('#!/bin/sh\ncase "$LD_LIBRARY_PATH:" in */_internal:*) exit 1;; esac\n'
                       'echo "ffmpeg version 8.0.1"\n', encoding='ascii')
    program.chmod(0o755)
    monkeypatch.setattr(ffmpeg.shutil, 'which', lambda _name: str(program))
    status = ffmpeg._check_path_lookup()
    assert status is not None and status.status == 'ready'


def _build_video(_tmp_path):
    video_ffmpeg_run.run_ffmpeg_output(['ffmpeg'], 'test', popen=subprocess.Popen)


def _start_caddy(tmp_path):
    caddy_process.spawn(tmp_path / 'caddy', tmp_path / 'Caddyfile')


def _open_folder(tmp_path):
    assert menu_manager_helpers.open_path(tmp_path)


@pytest.mark.parametrize('start', [_build_video, _start_caddy, _open_folder])
def test_each_start_place_gives_a_clean_environment(packed_linux, monkeypatch, tmp_path, start):  # noqa: F811
    """#831: the user's library path, none of ours."""
    process = MagicMock(stdout=io.StringIO())
    process.__enter__.return_value = process
    process.wait.return_value = 0
    started = MagicMock(return_value=process)
    monkeypatch.setattr(subprocess, 'Popen', started)
    monkeypatch.setattr(subprocess, 'run', started)
    monkeypatch.setattr(sys, 'platform', 'linux')
    start(tmp_path)
    assert started.call_args.kwargs['env']['LD_LIBRARY_PATH'] == packed_linux.user


# ---- the guard ---------------------------------------------------------

OWN = 'starts our own program, which sets its library path itself'
WINDOWS = 'icacls: Windows only, where nothing is changed'
SOURCE = 'runs from source only'
BROWSER = 'webbrowser: the process cleaned itself at its start'
WRAPPER = 'passes on the environment its caller gives; the callers are checked here'
UNREAL = 'gets the environment built for Unreal (unreal_executor/launch_env.py)'
WITHOUT_CLEAN_ENV = {
    'launcher/components.py': OWN,
    'manager/sethlans_manager/setup_mode/worker_cli.py': OWN,
    'manager/workers/services/scene_info/child_process.py': OWN,
    'launcher/paths.py': WINDOWS,
    'manager/sethlans_manager/tls_setup.py': WINDOWS,
    'manager/workers/services/secret_key.py': WINDOWS,
    'shared/cert_utils.py': WINDOWS,
    'shared/restrict_folder.py': WINDOWS,
    'launcher/container_entrypoint.py': SOURCE,
    'manager/sethlans_manager/dev_watchdog.py': SOURCE,
    'manager/sethlans_manager/migration_runner.py': SOURCE,
    'manager/setup.py': SOURCE,
    'launcher/browser_launch.py': BROWSER,
    'shared/tray/menu_section.py': BROWSER,
    'worker/sethlans_worker_agent/child_guard.py': OWN,
    'worker/sethlans_worker_agent/blender_process.py': WRAPPER,
    'worker/sethlans_worker_agent/utils/helper_process.py': WRAPPER,
    'worker/sethlans_worker_agent/unreal_executor/process_start.py': WRAPPER,
    'worker/sethlans_worker_agent/cards/vulkan_map.py': UNREAL,
    'worker/sethlans_worker_agent/unreal_executor/kernel_log.py': UNREAL,
    'worker/sethlans_worker_agent/unreal_executor/known_folder_probe.py': UNREAL,
    'worker/sethlans_worker_agent/unreal_executor/process_runner.py': UNREAL,
    'worker/sethlans_worker_agent/unreal_executor/user_state.py': UNREAL,
}
STARTS = {
    'subprocess': ('run', 'Popen', 'call', 'check_call', 'check_output', 'getoutput', 'getstatusoutput'),
    'os': ('system', 'popen', 'posix_spawn', 'posix_spawnp', 'execv', 'execve', 'execvp', 'execvpe', 'spawnv', 'spawnve'),
    'asyncio': ('create_subprocess_exec', 'create_subprocess_shell'),
    'helper_process': ('run',),  # the worker's own wrappers
    'blender_process': ('run', 'popen'),
    'process_start': ('popen',),
    'webbrowser': ('open', 'open_new', 'open_new_tab', 'get'),
}
MAY_START = re.compile(  # else not parsed: fast
    r'subprocess|(?:helper|blender)_process|process_start|webbrowser|os\.(?:system|popen|posix_spawn|exec|spawn)')
CLEAN = re.compile(r'\b(?:outside_env|clean_env_for_blender)\(')


def _annotations(tree):
    for node in ast.walk(tree):
        for field in ('annotation', 'returns'):
            part = getattr(node, field, None)
            if part is not None:
                yield from ast.walk(part)


def _starts_programs(tree) -> bool:
    """A start function is called or handed on (``popen=subprocess.Popen``); a type annotation is neither."""
    skipped = {id(node) for node in _annotations(tree)}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(alias.name in STARTS.get(node.module, ()) for alias in node.names):
            return True
        if (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and id(node) not in skipped
                and node.attr in STARTS.get(node.value.id, ())):
            return True
    return False


def test_no_new_start_place_forgets_the_clean_environment():
    """#831, #832: a file of the manager, the launcher, the worker or shared that starts a program uses
    ``shared.outside_env`` (or the worker's ``clean_env_for_blender``), or is listed above with the reason why it need not."""
    found = set()
    for pattern in ('launcher/**/*.py', 'shared/**/*.py', 'manager/*.py', 'manager/sethlans_manager/**/*.py',
                    'manager/workers/**/*.py', 'worker/**/*.py'):
        for path in REPO.glob(pattern):
            if 'managed_tools' in path.relative_to(REPO).parts:  # programs a worker run from source downloaded
                continue
            text = path.read_text(encoding='utf-8')
            if MAY_START.search(text) and not CLEAN.search(text) and _starts_programs(ast.parse(text)):
                found.add(path.relative_to(REPO).as_posix())
    assert found == set(WITHOUT_CLEAN_ENV)
