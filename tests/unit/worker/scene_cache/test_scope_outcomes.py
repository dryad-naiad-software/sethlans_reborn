# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Outcomes around the scene scope (Blender scenes SC-WK-2, SC-WK-4; Blender review m2, m3; concurrency
review C23-4, C23-5).

The executor runs with a fake Blender process; ``FakeScene`` stands in for the scope where the scene
itself does not matter, and a real scene cache is used for the publish-collision cases.
"""
import os
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import blender_executor, blender_stop, job_processor, system_monitor
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.cache import QUARANTINED
from sethlans_worker_agent.project_archive.layout import key16
from sethlans_worker_agent.scene_cache import SceneEntryBusy, runtime
from sethlans_worker_agent.scene_cache.acquire import acquire
from tests.unit.worker._scene_fake import FakeScene

from ._world import BLEND, LocalFetch, asset, make_scene_cache, sha256, write_frame

TM = 'sethlans_worker_agent.tool_manager.tool_manager_instance'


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
    events = []
    mocker.patch(f'{TM}.get_blender_executable_path', return_value=str(tmp_path / 'blender'))
    mocker.patch(f'{TM}.acquire_version', side_effect=lambda v: events.append(('acquire_version', v)))
    mocker.patch(f'{TM}.release_version', side_effect=lambda v: events.append(('release_version', v)))
    for name, value in (('WORKER_TEMP_DIR', tmp_path / 'temp'), ('WORKER_OUTPUT_DIR', tmp_path / 'output')):
        mocker.patch(f'sethlans_worker_agent.config.{name}', str(value))
    mocker.patch('sethlans_worker_agent.config.CPU_THREADS', 0)
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment', return_value=('RENDERING', None))
    output = tmp_path / 'output' / '31' / 'out' / 'frame_0001.png'
    return SimpleNamespace(popen=mocker.patch('subprocess.Popen'), tmp=tmp_path, events=events, output=output)


def _job(asset_data=None):
    return {'id': 31, 'scene_guard': False, 'name': 'outcomes', 'render_device': 'CPU', 'render_engine': 'CYCLES',
            'blender_version': '4.5.0', 'start_frame': 1, 'end_frame': 1,
            'output_file_pattern': 'out/frame_####.png', 'render_settings': {}, 'asset': asset_data or {'id': 1}}


class _CountingScene(FakeScene):
    """A FakeScene that notes, in ``events``, when the scope is entered and left."""

    def __init__(self, blend_path, events, changed=False):
        super().__init__(blend_path, changed)
        self.events = events

    def acquire(self, asset_data, job_id, abort):
        self.events.append(('scene', None))
        return super().acquire(asset_data, job_id, abort)


def test_the_version_is_held_from_before_the_download_to_after_the_scope(mocker, env):
    """m2: the version's refcount is taken before the scene scope (the download) and released after it."""
    scene = _CountingScene(env.tmp / 'scene.blend', env.events)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=scene.acquire)
    env.popen.return_value = _process(mocker)

    assert blender_executor.execute_blender_job(_job())[0] is True

    assert env.events == [('acquire_version', '4.5.0'), ('scene', None), ('release_version', '4.5.0')]
    assert scene.exits == 1


def test_a_failed_scene_still_releases_the_version(mocker, env):
    """m2: a scene failure before the scope releases the version it reserved."""
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=SceneEntryBusy())

    job = _job()
    result = blender_executor.execute_blender_job(job)

    assert [name for name, _v in env.events] == ['acquire_version', 'release_version']
    assert result[5] == blender_stop.STOPPED_MESSAGE and job[blender_stop.STOPPED_KEY] == blender_stop.SCENE_CHANGED


def _cancel(mocker, proc):
    proc.state['code'] = None
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment', return_value=('CANCELED', None))
    mocker.patch('sethlans_worker_agent.blender_stop.terminate_process_tree',
                 side_effect=lambda pid, job_id: proc.state.update(code=-15))


def _taken_over(mocker, proc):
    proc.state['code'] = None
    mocker.patch.object(system_monitor, 'WORKER_ID', 'this-worker')
    mocker.patch('sethlans_worker_agent.api_extras.get_job_assignment', return_value=('RENDERING', 'another-worker'))
    mocker.patch('sethlans_worker_agent.blender_stop.terminate_process_tree',
                 side_effect=lambda pid, job_id: proc.state.update(code=-15))


@pytest.mark.parametrize('arrange, check', [
    (_cancel, lambda result, job: result[1] is True and blender_stop.STOPPED_KEY not in job),
    (_taken_over, lambda result, job: job[blender_stop.STOPPED_KEY] == blender_stop.NOT_ASSIGNED),
], ids=['user-cancel', 'no-longer-assigned'])
def test_a_changed_scene_keeps_a_cancel_or_stop_and_deletes_its_output(mocker, env, arrange, check):
    """m3: the cancel or stop report is kept (no stray scene_changed hand-back); its output still goes."""
    scene, proc = FakeScene(env.tmp / 'scene.blend', changed=True), _process(mocker)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=scene.acquire)

    def render(command, **kwargs):
        write_frame(env.output, b'partial')
        return proc
    env.popen.side_effect = render
    arrange(mocker, proc)
    job = _job()

    result = blender_executor.execute_blender_job(job)

    assert result[0] is False and check(result, job) and result[6] is None and result[7] is None
    assert job.get(blender_stop.STOPPED_KEY) != blender_stop.SCENE_CHANGED and not env.output.exists()


def test_a_changed_scene_replaces_an_ordinary_failure(mocker, env):
    """m3: an ordinary failure is still handed back with scene_changed."""
    scene, proc = FakeScene(env.tmp / 'scene.blend', changed=True), _process(mocker, code=1)
    mocker.patch('sethlans_worker_agent.scene_cache.acquire', side_effect=scene.acquire)
    env.popen.return_value = proc
    job = _job()

    result = blender_executor.execute_blender_job(job)

    assert result[5] == blender_stop.STOPPED_MESSAGE and job[blender_stop.STOPPED_KEY] == blender_stop.SCENE_CHANGED


def _held_and_quarantined(sc):
    """The entry is held by a running job and quarantined (case b of C23-4)."""
    sc.archive.acquire(sha256(BLEND))
    sc.archive.quarantine(sha256(BLEND), 'test')
    assert sc.archive.state(sha256(BLEND)) == QUARANTINED


def _being_removed(sc):
    """Age eviction took the idle entry and its delete is still running (case a of C23-4)."""
    with sc.archive.lock:
        sc.archive.begin_eviction_locked([sc.archive.entry_locked(sha256(BLEND))])
        assert key16(sha256(BLEND)) in sc.archive.removing


@pytest.mark.parametrize('arrange', [_held_and_quarantined, _being_removed], ids=['quarantined-in-use', 'removing'])
def test_a_publish_collision_hands_back_before_any_download(tmp_path, arrange):
    """C23-4: no download is wasted and the job is not an ERROR: ``SceneEntryBusy`` (a hand-back)."""
    sc, fetch = make_scene_cache(tmp_path), LocalFetch(BLEND)
    with acquire(asset(BLEND, 'blend'), 1, Abort(), scene_cache=sc, fetch_factory=fetch):
        pass
    arrange(sc)

    with pytest.raises(SceneEntryBusy):
        with acquire(asset(BLEND, 'blend'), 2, Abort(), scene_cache=sc, fetch_factory=fetch):
            pass

    assert fetch.gets == 1


def test_the_poll_gate_is_closed_until_startup(tmp_path, mocker):
    """C23-5: before startup no Blender job is polled; a started, usable cache opens the gate."""
    mocker.patch('sethlans_worker_agent.job_processor.tool_manager_instance.scan_for_local_blenders',
                 return_value=[{'version': '4.5.0'}])
    mocker.patch.object(system_monitor, '_answered_blenders', frozenset({'4.5.0'}))
    mocker.patch.object(system_monitor, '_versions_ready', True)  # a required version is installed (#776)

    assert runtime.blender_jobs_allowed() is False
    assert job_processor._build_poll_params(['CPU']).get('available_versions') is None
    runtime.install_for_tests(make_scene_cache(tmp_path))
    assert runtime.blender_jobs_allowed() is True
    assert job_processor._build_poll_params(['CPU']).get('available_versions') == '4.5.0'


def test_a_job_meeting_an_unusable_cache_gets_no_local_path(tmp_path):
    """M5: the full reason stays in the log; the job error is the fixed text."""
    runtime.install_for_tests(None, f"{tmp_path} could not be recreated: [WinError 5]")

    with pytest.raises(runtime.SceneCacheUnavailable) as caught:
        runtime.current()

    assert str(tmp_path) not in str(caught.value) and runtime.NOT_READY in str(caught.value)
    assert str(tmp_path) in runtime.reason() and os.sep in runtime.reason()
