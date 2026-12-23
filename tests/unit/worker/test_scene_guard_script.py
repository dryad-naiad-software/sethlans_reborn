# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the scene guard reaches Blender (UR-SC-4, UR-OW-7); the guard itself runs in real Blender in
``tests/e2e/test_blender_scene_guard.py``."""
from pathlib import Path

import pytest

from sethlans_worker_agent import blender_executor, config, scene_guard_script
from sethlans_worker_agent.render_script import generate_render_config_script

SETTINGS = {'render.resolution_x': 64}


def _script(**kwargs):
    return generate_render_config_script(5, 'CYCLES', 'CPU', SETTINGS, **kwargs)


def test_a_job_without_the_guard_has_none_in_its_script():
    """UR-SC-4: an admin's job (``scene_guard`` false or missing) is unchanged."""
    assert '_sethlans_scene_guard' not in _script()


def test_the_guard_comes_last_and_the_script_compiles():
    """UR-SC-4: it runs after the user's settings, with the work copy and output folders as plain text."""
    script = _script(scene_guard=('C:\\work\\copy', 'C:\\out\\5'))
    assert script.index('scene.render.resolution_x') < script.index('def _sethlans_scene_guard')
    assert script.rstrip().endswith("_sethlans_scene_guard('C:\\\\work\\\\copy', 'C:\\\\out\\\\5')")
    compile(script, 'settings.py', 'exec')


STAMP_OFF = ("scene.render.use_stamp_hostname = False", "scene.render.use_stamp_filename = False")


def test_the_guarded_script_turns_off_the_hostname_and_file_name_stamps():
    """UR-OW-7: the compiled guarded script holds the two lines that set the stamp flags False."""
    settings = dict(SETTINGS, **{'render.use_stamp_hostname': True, 'render.use_stamp_filename': True})
    script = generate_render_config_script(5, 'CYCLES', 'CPU', settings, scene_guard=('C:\\w', 'C:\\o'))
    for line in STAMP_OFF:
        assert line in script
    compile(script, 'settings.py', 'exec')


def test_only_an_explicit_false_turns_the_guard_off():
    """UR-SC-4: a missing or malformed flag counts as guarded; only ``False`` skips it."""
    assert scene_guard_script.guard_for({'id': 5, 'scene_guard': False}) is None
    for flag in (None, 'false', 0, 'no'):
        job = {'id': 5, 'scene_guard': flag}
        assert scene_guard_script.guarded(job)
        with pytest.raises(ValueError):  # guarded, so a missing work copy is an error
            scene_guard_script.guard_for(job)
    with pytest.raises(ValueError):
        scene_guard_script.guard_for({'id': 5})


def test_the_flag_with_a_work_copy_gives_its_folder_and_the_job_s_output_folder(monkeypatch, tmp_path):
    """UR-SC-4: ``(work copy, <output>/<job id>)``."""
    monkeypatch.setattr(config, 'WORKER_OUTPUT_DIR', str(tmp_path / 'output'))
    job = {'id': 5, 'scene_guard': True, scene_guard_script.WORK_ROOT_KEY: str(tmp_path / 'work')}
    assert scene_guard_script.guard_for(job) == (str(tmp_path / 'work'), str(tmp_path / 'output' / '5'))


def test_the_executor_writes_the_guard_into_a_flagged_jobs_script(monkeypatch, tmp_path):
    """UR-SC-4: ``_write_script`` carries the flag through to the script the worker runs."""
    monkeypatch.setattr(config, 'WORKER_TEMP_DIR', str(tmp_path / 'temp'))
    monkeypatch.setattr(config, 'WORKER_OUTPUT_DIR', str(tmp_path / 'output'))
    job = {'id': 5, 'scene_guard': True, scene_guard_script.WORK_ROOT_KEY: str(tmp_path / 'work')}
    path = blender_executor._write_script(job, None)
    assert '_sethlans_scene_guard(' in Path(path).read_text(encoding='utf-8')
    registration = Path(scene_guard_script.register_path_for(path)).read_text(encoding='utf-8')
    assert '_sethlans_register_scene_guard(' in registration
    compile(registration, 'guard.py', 'exec')


def test_the_guard_script_comes_before_the_blend_on_the_command_line(monkeypatch, tmp_path):
    """UR-SC-4: registered before the scene is read, so it runs before the scene is evaluated."""
    job = {'id': 5, 'scene_guard': True}
    command = blender_executor._command(job, 'blender', 'a.blend', None, str(tmp_path / 's.py'), 'o/####', 'PNG')
    assert command.index(scene_guard_script.register_path_for(str(tmp_path / 's.py'))) < command.index('a.blend')
    assert command.index('a.blend') < command.index(str(tmp_path / 's.py'))
    plain = blender_executor._command({'id': 5, 'scene_guard': False}, 'blender', 'a.blend', None, 's.py', 'o/####', 'PNG')
    assert not any(part.endswith('.guard.py') for part in plain)
