# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#335: from source, no Blender the worker starts is given a ``SETHLANS_*`` variable.

One case per place that starts Blender. The Unreal launch has its own scrub and tests
(``unreal/test_env_and_config.py``).
"""
import io
import subprocess
import threading
from unittest.mock import MagicMock

import pytest

from sethlans_worker_agent import (
    blender_run, blender_thumbnail, config, env_cleanup, hardware_detection,
)
from sethlans_worker_agent.benchmark import command as benchmark_command
from sethlans_worker_agent.capacity import drift
from sethlans_worker_agent.tool_manager import tool_manager_instance

SECRET = 'SETHLANS_WORKER_ENROLLMENT_KEY'


def _render(tmp_path):
    blender_run.run_process(
        ['blender'], str(tmp_path / 'a.blend'), {'id': 1}, yield_monitor_factory=None,
        manual_stop_event=None, shutdown_event=None, resolved_output_pattern=str(tmp_path / 'f_####.png'),
        temp_script_path=None)


def _thumbnail(tmp_path):
    blender_thumbnail.render_exr_hdr_thumbnail(
        {'id': 1, 'scene_guard': False}, 'blender', str(tmp_path / 'a.blend'), 1, str(tmp_path / 'f_####.exr'), None)


def _benchmark(tmp_path):
    benchmark_command.run_blender(['blender'], str(tmp_path), threading.Event())


def _gpu_detection(tmp_path):
    hardware_detection._fill_gpu_details_cache()


def _drift_probe(tmp_path):
    drift.detect_physical_gpus_now()


@pytest.mark.parametrize('start', [_render, _thumbnail, _benchmark, _gpu_detection, _drift_probe])
def test_blender_is_not_given_worker_secrets_from_source(start, tmp_path, monkeypatch):
    """#335."""
    monkeypatch.setattr(env_cleanup.sys, 'frozen', False, raising=False)
    monkeypatch.setenv(SECRET, 'secret')
    monkeypatch.setenv('BLENDER_USER_RESOURCES', 'res')
    monkeypatch.setattr(config, 'WORKER_TEMP_DIR', str(tmp_path))
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', None)
    monkeypatch.setattr(hardware_detection, '_gpu_details_blender_exe', None)
    monkeypatch.setattr(tool_manager_instance, 'usable_blenders', lambda: [('5.0.1', 'blender')])
    monkeypatch.setattr(drift, '_detection_executable', lambda: 'blender')

    process = MagicMock(stdout=io.StringIO(), stderr=io.StringIO(), pid=1, returncode=0)
    process.wait.return_value = process.poll.return_value = 0
    process.__enter__.return_value = process
    process.communicate.return_value = ('[]', '')  # the GPU list: a detection that works runs once
    popen = MagicMock(return_value=process)
    run = MagicMock(return_value=MagicMock(stdout='[]', stderr='', returncode=0))
    monkeypatch.setattr(subprocess, 'Popen', popen)
    monkeypatch.setattr(subprocess, 'run', run)

    start(tmp_path)

    calls = popen.call_args_list + run.call_args_list
    assert len(calls) == 1
    env = calls[0].kwargs['env']
    assert env is not None and SECRET not in env
    assert env['BLENDER_USER_RESOURCES'] == 'res'
