# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The EXR/HDR thumbnail of a job without resolution keys takes the scene's own size (Blender scenes
SC-TH-1; test 22).

The thumbnail script's scene-size part runs against a minimal ``bpy`` stand-in holding scenes with
their own ``render.resolution_x``/``_y`` and ``resolution_percentage``.
"""
import sys
from types import ModuleType, SimpleNamespace

import pytest

from sethlans_worker_agent import blender_thumbnail


def _run_scene_size_script(monkeypatch, *sizes):
    scenes = [SimpleNamespace(render=SimpleNamespace(resolution_x=x, resolution_y=y, resolution_percentage=pct))
              for x, y, pct in sizes]
    bpy = ModuleType('bpy')
    bpy.data = SimpleNamespace(scenes=scenes)
    monkeypatch.setitem(sys.modules, 'bpy', bpy)
    exec('import bpy\n' + blender_thumbnail.SCENE_SIZE_SCRIPT, {})
    return [(s.render.resolution_x, s.render.resolution_y, s.render.resolution_percentage) for s in scenes]


def test_no_resolution_keys_leave_the_size_to_the_scene():
    settings = blender_thumbnail._build_thumbnail_settings({'render.image_settings.file_format': 'OPEN_EXR'}, 'CYCLES')

    assert not {'render.resolution_x', 'render.resolution_y', 'render.resolution_percentage'} & set(settings)
    assert blender_thumbnail.uses_scene_size({}) and not blender_thumbnail.uses_scene_size(
        {'render.resolution_x': 640, 'render.resolution_y': 480})


@pytest.mark.parametrize('scene, thumb', [
    ((3840, 2160, 50), (480, 270, 100)),   # 1920x1080 after the scene's own 50 %
    ((1080, 1920, 100), (480, 854, 100)),  # portrait keeps its aspect
    ((400, 300, 50), (256, 192, 100)),     # 200x150 is widened to the 256 px floor
], ids=['4k-at-50', 'portrait', 'small'])
def test_the_script_sizes_the_thumbnail_from_the_scene(monkeypatch, scene, thumb):
    """The same rule as a job with resolution keys, applied to the scene's effective size."""
    assert _run_scene_size_script(monkeypatch, scene) == [thumb]
    x, y = scene[0] * scene[2] // 100, scene[1] * scene[2] // 100
    keyed = blender_thumbnail._build_thumbnail_settings({'render.resolution_x': x, 'render.resolution_y': y}, 'CYCLES')
    assert (keyed['render.resolution_x'], keyed['render.resolution_y']) == thumb[:2]


def test_the_thumbnail_pass_appends_the_script_only_without_resolution_keys(mocker, tmp_path):
    mocker.patch('sethlans_worker_agent.config.WORKER_TEMP_DIR', str(tmp_path / 'temp'))
    scripts = []

    def popen(command, **kwargs):
        with open(command[command.index('--python') + 1], encoding='utf-8') as handle:
            scripts.append(handle.read())
        proc = mocker.Mock(pid=1)
        proc.wait.return_value = 1  # a failed pass only drops the thumbnail
        proc.stdout.readline = proc.stderr.readline = mocker.Mock(return_value='')
        return proc
    mocker.patch('subprocess.Popen', side_effect=popen)
    for settings in ({}, {'render.resolution_x': 1920, 'render.resolution_y': 1080}):
        job = {'id': 22, 'scene_guard': False, 'render_engine': 'BLENDER_EEVEE_NEXT', 'render_settings': settings}
        blender_thumbnail.render_exr_hdr_thumbnail(job, 'blender', str(tmp_path / 'scene.blend'), 1,
                                                   str(tmp_path / 'out' / 'f_####.exr'), None)

    assert [blender_thumbnail.SCENE_SIZE_SCRIPT in script for script in scripts] == [True, False]
