# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""BM-6, BM-7, BM-9, BM-11: one benchmark run: the command and script, the time, the failures, the stop and the end."""
import dataclasses
import subprocess
import threading
from pathlib import Path

import pytest

from sethlans_worker_agent.api_benchmark import ReportOutcome
from sethlans_worker_agent.benchmark import BENCHMARK_TIMEOUT_SECONDS, BLEND_SHA256, command, due, report, runner
from sethlans_worker_agent.blender_failure import SETTINGS_SCRIPT_EXIT_CODE
from sethlans_worker_agent.capacity import WorkerCapacity
from sethlans_worker_agent.capacity.bench_hold import BENCH_OWNER, hold
from sethlans_worker_agent.cards.in_use import CardInUse
from sethlans_worker_agent.gpu_device_script import GPU_CHECK_MARKER
from sethlans_worker_agent.render_script import generate_render_config_script
from sethlans_worker_agent.utils.file_hasher import calculate_file_sha256
from tests.unit.worker.benchmark._bench import live
from tests.unit.worker.executors._fakes import key

FIXTURES = Path(__file__).parent / 'fixtures'
FIVE_TWO = (FIXTURES / 'blender_5_2_two_frames.txt').read_text(encoding='utf-8')


def _times(first, second):
    return f"Time: 00:{first:05.2f} (Saving: 00:00.08)\nTime: 00:{second:05.2f} (Saving: 00:00.08)\n"


def _script(profile, device_key, device):
    return generate_render_config_script(-1, 'CYCLES', device, command.settings_for(device_key),
                                         reservation=command.reservation_for(profile, device_key))


def test_the_packaged_scene_has_its_pinned_hash():
    """BM-11: the file in the package is the one whose SHA-256 is pinned."""
    from sethlans_worker_agent import config
    assert calculate_file_sha256(config.BENCHMARK_BLEND_FILE_PATH) == BLEND_SHA256


def test_the_settings_script_sets_the_samples_of_the_device_class(monkeypatch):
    """BM-6, #843: 1024 samples for a card, 128 for the CPU; the fixed size and the persistent data for both."""
    profile, _ = live(monkeypatch, gpu_slot_count=1)
    card, cpu = _script(profile, key(0), 'GPU'), _script(profile, 'cpu', 'CPU')
    assert 'scene.cycles.samples = 1024' in card and 'scene.cycles.samples = 128' in cpu
    assert "bpy.context.scene.cycles.device = 'GPU'" in card and "bpy.context.scene.cycles.device = 'CPU'" in cpu
    for script in (card, cpu):
        for setting in ('resolution_x = 960', 'resolution_y = 540', 'resolution_percentage = 100',
                        'use_persistent_data = True', 'use_adaptive_sampling = False', 'use_denoising = False'):
            assert setting in script


def test_the_card_run_selects_one_card_even_in_combined_mode(monkeypatch):
    """BM-6: each card is measured alone, on its own backend."""
    profile, _ = live(monkeypatch, gpu_slot_count=1, gpu_mode='combined')
    reservation = command.reservation_for(profile, key(1))
    assert (reservation.device_used, reservation.card_keys, reservation.gpu_mode) == ('GPU', (key(1),), 'split')
    assert [card.key for card in reservation.job_cards] == [key(1)]


def test_the_command_is_a_jobs_with_threads_for_the_cpu_only(monkeypatch):
    """BM-6, UR-SC-2: ``--factory-startup --disable-autoexec -b``, script, PNG, frames 1-2; ``--threads`` for ``cpu`` only."""
    profile, _ = live(monkeypatch, gpu_slot_count=1)
    card = command.command_for('blender', 'script.py', 'out/frame_####', command.reservation_for(profile, key(0)),
                               profile)
    cpu = command.command_for('blender', 'script.py', 'out/frame_####', command.reservation_for(profile, 'cpu'),
                              dataclasses.replace(profile, cpu_threads_effective=6))
    assert card[:4] == ['blender', '--factory-startup', '--disable-autoexec', '-b'] and '--threads' not in card
    assert cpu[cpu.index('--threads') + 1] == '6'  # from the run's own profile, not the live capacity
    for argv in (card, cpu):
        assert argv[argv.index('--python') + 1] == 'script.py' and '--python-exit-code' in argv
        assert argv[-9:] == ['-o', 'out/frame_####', '-F', 'PNG', '-s', '1', '-e', '2', '-a']


@pytest.mark.parametrize('device_key, second, expected', [('cpu', 5.30, 42.4), (key(0), 2.08, 2.08)])
def test_the_second_frames_time_is_the_figure_and_the_cpu_is_scaled_once(device_key, second, expected):
    """BM-6, BM-7, BM-9: frame 2's time; x CPU_SAMPLE_SCALE (8) for ``cpu``, unscaled for a card."""
    result = runner.evaluate(device_key, 0, _times(1.0, second), '')
    assert result.seconds == expected


def test_the_body_is_built_from_the_scaled_figure_only(monkeypatch):
    """BM-9: the scale is applied before the body is built, so the body carries the figure as it is sent."""
    _, devices = live(monkeypatch, gpu_slot_count=1)
    cpu = devices[-1]
    body = report.build_body(cpu, backend='CPU', blender_version='4.5.3', epoch=3, threads=15,
                             seconds=report.reported_seconds('cpu', 5.30))
    assert body == {'device_key': 'cpu', 'identity': cpu['identity'], 'settings_sig': cpu['settings_sig'],
                    'backend': 'CPU', 'status': 'done', 'seconds': 42.4, 'blender_version': '4.5.3', 'epoch': 3,
                    'threads': 15}
    failed = report.build_body(devices[0], backend='OPTIX', blender_version='4.5.3', epoch=3, threads=None,
                               seconds=None, error='x' * 900)
    assert failed['status'] == 'failed' and failed['seconds'] is None and len(failed['error']) == 500
    assert 'threads' not in failed


@pytest.mark.parametrize('code, stdout, stderr, text', [
    (0, _times(1, 1).splitlines()[0], '', 'two were expected'),
    (3, FIVE_TWO, 'boom', 'exited with code 3'),
    (SETTINGS_SCRIPT_EXIT_CODE, '', 'Traceback (most recent call last):\nValueError: bad', 'settings script failed'),
    (87, '', f"{GPU_CHECK_MARKER} no device", 'GPU device check failed'),
    (0, _times(0.001, 0.001), '', 'outside the range')])
def test_a_run_without_two_times_or_with_an_error_is_a_failed_run(code, stdout, stderr, text):
    """BM-7: one time, a non-zero exit, a failed settings script or GPU check, an implausible time all fail."""
    result = runner.evaluate('cpu', code, stdout, stderr)
    assert result.seconds is None and text in result.error


class _Process:
    pid = 4242

    def __init__(self, waits):
        self.calls, self.waits = 0, waits

    def wait(self, timeout=None):
        self.calls += 1
        if self.calls <= self.waits:
            raise subprocess.TimeoutExpired('blender', timeout)
        return -15


def test_a_shutdown_stops_the_process_tree(monkeypatch):
    """BM-6: the run's stop event ends Blender's tree and the reason is ``stopped`` (nothing is reported)."""
    killed = []
    monkeypatch.setattr(command, 'terminate_process_tree', killed.append)
    stop = threading.Event()
    stop.set()
    assert command._wait(_Process(1), stop) == (-15, 'stopped') and killed == [4242]


def test_the_timeout_stops_the_process_tree(monkeypatch):
    """BM-6, BM-8: after BENCHMARK_TIMEOUT_SECONDS the tree is stopped; the reason is ``timeout``."""
    killed, now = [], [0.0]
    monkeypatch.setattr(command, 'terminate_process_tree', killed.append)
    monkeypatch.setattr(command, '_clock', lambda: now.__setitem__(0, now[0] + BENCHMARK_TIMEOUT_SECONDS / 2) or now[0])
    assert command._wait(_Process(2), threading.Event()) == (-15, 'timeout') and killed == [4242]


def _run(monkeypatch, capacity, blender):
    profile = capacity.profile
    _, devices = live(monkeypatch, gpu_slot_count=2)
    monkeypatch.setattr(command, 'run_blender', blender)
    return runner.Run(capacity=capacity, device=devices[0], profile=profile, exe='blender', version='4.5.3', epoch=1,
                      shutdown_event=threading.Event())


def test_a_wrong_scene_hash_is_a_failed_run_before_blender_starts(monkeypatch, tmp_path):
    """BM-11: a mismatch fails the run and Blender is never started."""
    scene = tmp_path / 'other.blend'
    scene.write_bytes(b'not the scene')
    monkeypatch.setattr('sethlans_worker_agent.config.BENCHMARK_BLEND_FILE_PATH', scene)
    started = []
    capacity = WorkerCapacity(live(monkeypatch)[0])
    result = runner.measure(_run(monkeypatch, capacity, lambda *args: started.append(args)))
    assert result.error == runner.HASH_MISMATCH and started == []


def test_the_run_reports_then_releases_and_wakes_the_loop(monkeypatch, tmp_path):
    """BM-6 End: the outcome is recorded before the slot is released; then the loop is woken."""
    monkeypatch.setattr('sethlans_worker_agent.config.WORKER_TEMP_DIR', tmp_path)
    capacity = WorkerCapacity(live(monkeypatch)[0])
    run = _run(monkeypatch, capacity, lambda argv, cwd, stop: (0, FIVE_TWO, '', None))
    events, posted = [], []

    def post(body, stop=None):
        posted.append(body)
        events.append(('posted', capacity.gpu_assignments_snapshot()))
        return ReportOutcome('reported', 200)
    monkeypatch.setattr('sethlans_worker_agent.api_benchmark.post_report', post)
    monkeypatch.setattr(runner.poll_wake, 'wake', lambda: events.append('woken'))
    assert hold(capacity, run.device['device_key']) is not None
    runner._thread_main(run, lambda: events.append('version released'))
    assert posted[0]['seconds'] == 5.30 and posted[0]['status'] == 'done' and posted[0]['epoch'] == 1
    assert events[0] == ('posted', {run.device['device_key']: BENCH_OWNER})  # still held while it is sent
    assert events[1:] == ['version released', 'woken'] and capacity.gpu_assignments_snapshot() == {}
    assert run.device['device_key'] in {k[0] for k in due._reported} and not runner.running()


def test_a_run_cut_short_by_a_shutdown_sends_nothing(monkeypatch, tmp_path):
    """BM-6 Stop: a worker shutdown stops Blender and reports nothing; the device is not left in the has-run set."""
    monkeypatch.setattr('sethlans_worker_agent.config.WORKER_TEMP_DIR', tmp_path)
    capacity = WorkerCapacity(live(monkeypatch)[0])
    run = _run(monkeypatch, capacity, lambda argv, cwd, stop: (-15, '', '', 'stopped'))
    posted = []
    monkeypatch.setattr('sethlans_worker_agent.api_benchmark.post_report', lambda *args: posted.append(args))
    due.mark_started(run.device)
    hold(capacity, run.device['device_key'])
    runner._thread_main(run, lambda: None)
    assert posted == [] and capacity.gpu_assignments_snapshot() == {} and not due._has_run


@pytest.mark.parametrize('backend, card_key', [('CUDA', key(0)), ('OPTIX', key(0)), ('HIP', key(0)),
                                               ('ONEAPI', key(0)), ('METAL', 'apple-gpu')])
def test_every_backend_gets_its_own_card_selected_and_reported(monkeypatch, backend, card_key):
    """BM-6, BM-9: the script, the one-card reservation and the report's backend follow the card's backend."""
    profile, _ = live(monkeypatch, gpu_slot_count=1)
    card = CardInUse(card_key, 'Card', f'{backend}_Card_0000:01:00', backend)
    profile = dataclasses.replace(profile, cards=(card,))
    script = _script(profile, card_key, 'GPU')
    assert 'scene.cycles.samples = 1024' in script and backend in script
    assert command.reservation_for(profile, card_key).card_keys == (card_key,)
    run = runner.Run(capacity=None, device={'device_key': card_key, 'identity': 'x', 'settings_sig': 'a' * 64},
                     profile=profile, exe='b', version='4.5.3', epoch=1, shutdown_event=threading.Event())
    sent = []
    monkeypatch.setattr(runner.report, 'send', lambda device, body, stop=None: sent.append(body))
    runner._report(run, runner.Measurement(seconds=2.0))
    assert sent[0]['backend'] == backend


def test_a_run_with_fewer_than_two_times_names_the_last_blender_error():
    """BM-7: the last ``Error:`` line of stdout is added to the failure text."""
    result = runner.evaluate('cpu', 0, "Error: Cannot read file\nError: No render device\n", '')
    assert result.seconds is None and result.error.endswith('Error: No render device')


def test_a_missing_scene_file_is_its_own_failed_run(monkeypatch, tmp_path):
    """BM-11: a missing file is told apart from a changed one, and Blender is not started."""
    monkeypatch.setattr('sethlans_worker_agent.config.BENCHMARK_BLEND_FILE_PATH', tmp_path / 'gone.blend')
    capacity = WorkerCapacity(live(monkeypatch)[0])
    run = _run(monkeypatch, capacity, lambda *args: pytest.fail('Blender must not start'))
    assert runner.measure(run).error == runner.SCENE_MISSING


def test_a_blender_that_cannot_be_stopped_keeps_its_hold_and_ends_all_benchmarks(monkeypatch, tmp_path):
    """BM-6: the hold is not released (no later release can free a live Blender); no benchmark runs again."""
    monkeypatch.setattr('sethlans_worker_agent.config.WORKER_TEMP_DIR', tmp_path)
    capacity = WorkerCapacity(live(monkeypatch)[0])
    run = _run(monkeypatch, capacity, lambda argv, cwd, stop: (-1, '', '', command.UNKILLABLE))
    hold(capacity, run.device['device_key'])
    released = []
    runner._thread_main(run, lambda: released.append(True))
    assert capacity.gpu_assignments_snapshot() == {run.device['device_key']: BENCH_OWNER}
    assert released == [] and due.is_stuck() and not runner.running()


def test_an_error_after_blender_started_stops_it(monkeypatch):
    """BM-6: an error after Blender started stops its process tree."""
    killed = []
    process = type('P', (), {'pid': 7, 'stdout': None, 'stderr': None, 'poll': lambda self: None})()
    monkeypatch.setattr(command.subprocess, 'Popen', lambda *args, **kwargs: process)
    monkeypatch.setattr(command, 'terminate_process_tree', killed.append)
    monkeypatch.setattr(command.threading, 'Thread', lambda **kwargs: (_ for _ in ()).throw(RuntimeError('no thread')))
    with pytest.raises(RuntimeError):
        command.run_blender(['b'], '.', threading.Event())
    assert killed == [7]
