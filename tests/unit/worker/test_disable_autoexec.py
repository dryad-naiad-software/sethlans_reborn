# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Every Blender command line the worker builds passes ``--disable-autoexec`` beside ``--factory-startup``
(UR-SC-2): the render, the thumbnail pass, the benchmark, the drift check and the GPU list.
"""
import json

from sethlans_worker_agent import blender_executor, hardware_detection
from sethlans_worker_agent.blender_thumbnail import render_exr_hdr_thumbnail
from sethlans_worker_agent.capacity import drift
from sethlans_worker_agent.tool_manager import tool_manager_instance

RAW = [{'index': 0, 'name': 'AMD Radeon', 'type': 'HIP', 'id': 'HIP_A'}]


def _both_flags(command):
    assert '--factory-startup' in command and '--disable-autoexec' in command, command
    return True


def test_the_render_command_has_both_flags():
    """UR-SC-2: the job's render."""
    command = blender_executor._command({'id': 1, 'scene_guard': False}, 'blender', 'a.blend', None, 's.py', 'out/####', 'PNG')
    assert _both_flags(command) and command.index('--disable-autoexec') < command.index('-b')


def test_the_thumbnail_command_has_both_flags(mocker, tmp_path):
    """UR-SC-2: the thumbnail pass of an EXR render."""
    mocker.patch('sethlans_worker_agent.config.WORKER_TEMP_DIR', str(tmp_path / 'temp'))
    mocker.patch('sethlans_worker_agent.blender_thumbnail.generate_render_config_script', return_value='import bpy')
    process = mocker.Mock()
    process.wait.return_value = 1
    for stream in (process.stdout, process.stderr):
        stream.readline.return_value = ''
    popen = mocker.patch('subprocess.Popen', return_value=process)
    job = {'id': 9, 'scene_guard': False,
           'render_settings': {'render.resolution_x': 640, 'render.resolution_y': 360,
                               'render.image_settings.file_format': 'OPEN_EXR'}}
    render_exr_hdr_thumbnail(job, 'blender', str(tmp_path / 'scene.blend'), 1, str(tmp_path / 'out' / 'r_####.exr'), None)
    assert _both_flags(popen.call_args.args[0])


def test_the_drift_detection_command_has_both_flags(mocker, monkeypatch):
    """UR-SC-2: the drift check's fresh GPU detection."""
    monkeypatch.setattr(drift, '_detection_executable', lambda: 'blender')
    run = mocker.patch('sethlans_worker_agent.gpu_probe.blender_process.run',
                       return_value=mocker.MagicMock(stdout=json.dumps(RAW)))
    drift.detect_physical_gpus_now()
    assert _both_flags(run.call_args.args[0])


def test_the_gpu_list_command_has_both_flags(mocker, monkeypatch):
    """UR-SC-2: the first GPU detection."""
    monkeypatch.setattr(hardware_detection, '_gpu_details_cache', None)
    monkeypatch.setattr(hardware_detection, '_gpu_details_blender_exe', None)
    mocker.patch.object(tool_manager_instance, 'usable_blenders', return_value=[('5.0.1', 'blender')])
    run = mocker.patch('sethlans_worker_agent.gpu_probe.blender_process.run',
                       return_value=mocker.MagicMock(stdout=json.dumps(RAW)))
    hardware_detection.get_gpu_device_details()
    assert _both_flags(run.call_args.args[0])
