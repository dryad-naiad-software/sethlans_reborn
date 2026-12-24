# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One scene scope per job, from acquire to the end (Blender scenes SC-WK-4; test 16).

The executor runs with a fake Blender process. ``FakeScene`` counts the scope's exits; the
changed-scene case uses a real scene cache whose entry is touched while "Blender" renders.
"""
import os
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import blender_executor, blender_stop, job_processor, job_report
from sethlans_worker_agent.executors.base import ExecutionContext
from sethlans_worker_agent.executors.blender import BlenderExecutor
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.fs_unlink import is_read_only
from sethlans_worker_agent.scene_cache import runtime
from sethlans_worker_agent.scene_cache.acquire import acquire
from tests.unit.worker._scene_fake import FakeScene

from ._world import BLEND, LocalFetch, asset, make_scene_cache, sha256, write_frame


def _process(mocker, code=0):
    proc = mocker.Mock(pid=4242)
    state = {'code': code}
    proc.poll.side_effect = lambda: state['code']
    proc.wait.side_effect = lambda timeout=None: state['code']
    proc.stdout.readline = mocker.Mock(return_value='')
    proc.stderr.readline = mocker.Mock(return_value='')
    proc.state = state
    return proc


@pytest.fixture
def env(mocker, tmp_path):
    tm = 'sethlans_worker_agent.tool_manager.tool_manager_instance'
    mocker.patch(f'{tm}.get_blender_executable_path', return_value=str(tmp_path / 'blender'))
    mocker.patch(f'{tm}.acquire_version')
    mocker.patch(f'{tm}.release_version')
    for name, value in (('WORKER_TEMP_DIR', tmp_path / 'temp'), ('WORKER_OUTPUT_DIR', tmp_path / 'output')):
        mocker.patch(f'sethlans_worker_agent.config.{name}', str(value))
    mocker.patch('sethlans_worker_agent.config.CPU_THREADS', 0)
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment', return_value=('RENDERING', None))
    return SimpleNamespace(popen=mocker.patch('subprocess.Popen'), tmp=tmp_path)


def _job(settings=None, asset_data=None):
    return {'id': 16, 'scene_guard': False, 'name': 'scope', 'render_device': 'CPU', 'render_engine': 'CYCLES',
            'blender_version': '4.5.0', 'start_frame': 1, 'end_frame': 1,
            'output_file_pattern': 'out/frame_####.png', 'render_settings': settings or {},
            'asset': asset_data or {'id': 1}}


def _cancel(mocker, env, proc):
    proc.state['code'] = None
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment', return_value=('CANCELED', None))
    mocker.patch('sethlans_worker_agent.blender_stop.terminate_process_tree',
                 side_effect=lambda pid, job_id: proc.state.update(code=-15))


def _script_fails(mocker, env, proc):
    mocker.patch.object(blender_executor, 'generate_render_config_script', side_effect=RuntimeError('bad'))


def _render_fails(mocker, env, proc):
    proc.state['code'] = 1


@pytest.mark.parametrize('arrange, success', [
    (lambda mocker, env, proc: None, True),
    (_render_fails, False),
    (_cancel, False),
    (_script_fails, False),
], ids=['success', 'render-failure', 'cancel', 'settings-script-failure'])
def test_the_scope_exits_exactly_once(mocker, env, arrange, success):
    scene, proc = FakeScene(env.tmp / 'w' / 'scene.blend'), _process(mocker)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=scene.acquire)
    env.popen.return_value = proc
    arrange(mocker, env, proc)

    result = blender_executor.execute_blender_job(_job())

    assert result[0] is success and scene.exits == 1


def test_an_early_stop_exits_the_scope_once(mocker, env):
    stop, scene = threading.Event(), FakeScene(env.tmp / 'scene.blend')

    def acquire(asset_data, job_id, abort):
        stop.set()  # the worker shuts down while the scene was fetched
        return scene.acquire(asset_data, job_id, abort)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=acquire)

    result = blender_executor.execute_blender_job(_job(), shutdown_event=stop)

    assert result[5] == blender_stop.STOPPED_MESSAGE and scene.exits == 1
    env.popen.assert_not_called()


def test_the_thumbnail_pass_runs_inside_the_scope(mocker, env):
    scene, seen = FakeScene(env.tmp / 'scene.blend'), []
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=scene.acquire)
    env.popen.return_value = _process(mocker)
    mocker.patch('sethlans_worker_agent.blender_thumbnail.render_exr_hdr_thumbnail',
                 side_effect=lambda *a, **k: seen.append(scene.exits) or str(env.tmp / 'thumb.png'))

    result = blender_executor.execute_blender_job(_job({'render.image_settings.file_format': 'OPEN_EXR'}))

    assert result[0] is True and seen == [0] and scene.exits == 1


def _cached_blend(tmp_path):
    """A published scene cache holding ``BLEND`` (downloaded once by a previous job)."""
    sc = make_scene_cache(tmp_path)
    with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=LocalFetch(BLEND)):
        pass
    runtime.install_for_tests(sc)
    return sc


def test_a_changed_scene_deletes_the_output_and_hands_the_job_back(mocker, env):
    """SC-WK-4: stat mismatch -> entry quarantined, output deleted, one scene_changed hand-back, never DONE."""
    sc = _cached_blend(env.tmp)
    job = _job(asset_data=asset(BLEND, 'blend'))
    output = env.tmp / 'output' / '16' / 'out' / 'frame_0001.png'

    def render(command, **kwargs):
        write_frame(output, b'png')
        cached = sc.archive.entry_dir(sha256(BLEND)) / 'tree' / 'scene.blend'
        os.utime(cached, ns=(0, os.stat(cached).st_mtime_ns + 10 ** 9))  # changed during the job
        return _process(mocker)
    env.popen.side_effect = render
    hand_back = mocker.patch('sethlans_worker_agent.blender_hand_back.hand_back', return_value=True)
    update = mocker.patch('sethlans_worker_agent.api_handler.update_job_status')

    result = BlenderExecutor().execute(job, ExecutionContext(None, None, None, None))
    job_report.report_result(job, result, job_processor)

    assert result.stopped and result.stop_reason == blender_stop.SCENE_CHANGED
    assert not output.exists() and sc.archive.state(sha256(BLEND)) is None  # quarantined and disposed
    hand_back.assert_called_once_with(16, blender_stop.SCENE_CHANGED)
    update.assert_not_called()


def test_removing_the_work_copy_keeps_the_entry_read_only_and_intact(mocker, env):
    sc = _cached_blend(env.tmp)
    env.popen.return_value = _process(mocker)

    assert blender_executor.execute_blender_job(_job(asset_data=asset(BLEND, 'blend')))[0] is True

    cached = sc.archive.entry_dir(sha256(BLEND)) / 'tree' / 'scene.blend'
    st = os.stat(cached)
    assert cached.read_bytes() == BLEND and is_read_only(st) and st.st_nlink == 1
    assert list(sc.archive.layout.w.iterdir()) == [] and sc.archive.refcount(sha256(BLEND)) == 0


@pytest.mark.parametrize('card_lost, in_trash, checked', [(False, 1, False), (True, 0, True)],
                         ids=['worker-shuts-down', 'card-lost'])
def test_only_a_shutdown_skips_the_scene_check_and_the_delete(mocker, env, card_lost, in_trash, checked):
    """#690: the next start empties ``trash/`` and the next use checks the entry; a lost card is in no hurry."""
    sc, shutdown = _cached_blend(env.tmp), threading.Event()
    job = _job(asset_data=asset(BLEND, 'blend'))
    blender_stop.register_card_stop(job)

    def render(command, **kwargs):
        cached = sc.archive.entry_dir(sha256(BLEND)) / 'tree' / 'scene.blend'
        os.utime(cached, ns=(0, os.stat(cached).st_mtime_ns + 10 ** 9))  # what the check would find
        if card_lost:
            assert blender_stop.request_card_stop(job['id'])
        else:
            shutdown.set()
        return _process(mocker, code=1)
    env.popen.side_effect = render

    try:
        result = blender_executor.execute_blender_job(job, shutdown_event=shutdown)
    finally:
        blender_stop.reset_for_tests()

    assert result[0] is False and job[blender_stop.STOPPED_KEY]
    layout = sc.archive.layout
    assert list(layout.w.iterdir()) == [] and len(list(layout.trash.iterdir())) == in_trash
    assert (sc.archive.state(sha256(BLEND)) is None) is checked  # quarantined by the check
    assert sc.archive.refcount(sha256(BLEND)) == 0
