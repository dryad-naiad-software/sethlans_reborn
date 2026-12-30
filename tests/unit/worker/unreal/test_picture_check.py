# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the log of a start on Linux does to the job, through the flow that made the start (#755)."""
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import card_watch, job_flow, pilot, warmup
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure, LocalConflict, Refused
from sethlans_worker_agent.unreal_executor.phases import PhaseRun
from sethlans_worker_agent.unreal_executor.render_check import RenderCheck
from sethlans_worker_agent.unreal_executor.windows_values import log_checks
from sethlans_worker_agent.unreal_executor.windows_values.check import ProjectValues
from tests._unreal_system import LINUX, pin_system

from ._executor_fakes import outcome
from .test_job_flow_card import _flow
from .test_pilot_flow_failure import failing_flow, launch
from .windows_values.test_log_checks import CANNOT_PLAY, NO_PLUGIN, OLD_MESA, RT_OFF, RT_ON, SHADERS_ON, SM6

NO_DENOISER = 'LogNNEDenoiser: Error: Could not create denoiser!'
GOOD = [*SM6, RT_ON, SHADERS_ON]
VALUES = ProjectValues(ray_tracing=True, ray_tracing_mode='Full')
WITH_PLUGIN = ProjectValues(sound_plugins={'ReverbPlugin': 'Mine'})
SM5 = [SM6[1].replace('SM6', 'SM5')]


class Runner:
    """Answers each launch with a log and an outcome."""
    project_dir, runs = None, ()

    def __init__(self, folder, lines, result):
        self.path, self.result = folder / 'start.log', result
        if lines is not None:
            self.path.write_text('\n'.join(lines) + '\n', encoding='utf-8')

    def launch(self, phase, attempt, launch, **options):
        return PhaseRun(phase, 1, self.result, self.path)


@pytest.fixture()
def start(tmp_path, monkeypatch):
    """``start(phase, lines, ...)``: one start through the flow; ``start.warm``: the warm-ups that count."""
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(job_flow.queue_prep, 'warmup_params', lambda *args, **options: {})
    monkeypatch.setattr(job_flow.queue_prep, 'write_json', lambda *args: None)
    warm = []
    monkeypatch.setattr(warmup, 'record_success', lambda *args: warm.append(args))

    def run(phase, lines, values=VALUES, kind='render', check=None, **result):
        flow = _flow(None, None, kind='render', tmp_path=tmp_path)
        flow.params = SimpleNamespace(is_audio=kind == 'audio', is_pilot=False, map='/Game/M', sequence='/Game/S',
                                      merged=[], job_id=42, frame=0)
        flow.choice, flow.values = SimpleNamespace(key='pci:0000:01:00.0'), values
        flow._adapter_ctx = lambda: None
        flow.builders = SimpleNamespace(build_warmup=lambda *a, **k: None, build_render=lambda *a, **k: None)
        flow.job = SimpleNamespace(log=lambda *a: None, script=lambda name: None, warmup_params=None,
                                   warmup_result=tmp_path / 'warmup_result.json')
        flow.config = SimpleNamespace(step_frames=1, step_seconds=1, hold_seconds=1, warmup_limit_s=3600, profile=None,
                                      log_max_bytes=1 << 20)
        flow.runner = Runner(tmp_path, lines, outcome(**result))
        if phase == 'warmup':
            flow.warm_up(SimpleNamespace(playback_range=(0, 1), camera_cut_starts=()), 1)
        else:
            flow._check_render = lambda run, prep: _judged(run, check)
            flow.render(SimpleNamespace(queue_asset='/Game/Q'), 1)
        return flow.summary
    run.warm = warm
    return run


def _judged(run, check):
    if run.outcome.exit_code:
        raise JobFailure('It crashed.')
    return check or RenderCheck(scan=None)


@pytest.mark.parametrize('phase', ['warmup', 'render'])
def test_a_good_log_passes(start, phase):
    """UL-PIC-1, UL-PIC-3."""
    assert start(phase, GOOD).warnings() == ()
    assert len(start.warm) == (phase == 'warmup')


@pytest.mark.parametrize('kind', ['render', 'audio'])
@pytest.mark.parametrize('phase', ['warmup', 'render'])
@pytest.mark.parametrize('lines, reason', [
    ([], log_checks.NO_SM6), (SM5, log_checks.NO_SM6), ([*SM6, OLD_MESA, RT_OFF], 'Using MESA RADV'),
], ids=['silent', 'old shader model', 'no ray tracing'])
def test_a_wrong_picture_refuses_the_job(start, phase, kind, lines, reason):
    """UL-PIC-1, UL-PIC-3: a warm-up ends the job before the render, and never counts as done."""
    with pytest.raises(Refused) as info:
        start(phase, lines, kind=kind)
    assert reason in info.value.message and not start.warm


@pytest.mark.parametrize('phase', ['warmup', 'render'])
@pytest.mark.parametrize('lines, refused', [([], False), (GOOD, False), (None, False), (SM5, True),
                                            ([*SM6, RT_OFF], True)], ids=['silent', 'good', 'no log', 'sm5', 'rt'])
def test_a_failed_start_keeps_its_own_reason_unless_the_log_has_a_better_one(start, phase, lines, refused):
    """UL-PIC-1, UL-PIC-3: a crash before the lines says nothing about them."""
    with pytest.raises(JobFailure) as info:
        start(phase, lines, exit_code=3)
    assert isinstance(info.value, Refused) is refused
    if refused:
        assert info.value.__cause__ is not None


def test_a_render_that_runs_again_is_not_judged_yet(start):
    """UL-PIC-5: the second attempt is."""
    assert start('render', [*GOOD, NO_DENOISER], check=RenderCheck(scan=None, retry='cancelled')).warnings() == ()


def test_the_proof_of_the_card_comes_first(start, monkeypatch):
    """UL-CARD-6, UL-PIC-3: another card's log must not refuse the project."""
    def not_proven(*args):
        raise LocalConflict('local_conflict', 'another card')
    monkeypatch.setattr(card_watch, 'accept', not_proven)
    for phase in ('warmup', 'render'):
        with pytest.raises(LocalConflict):
            start(phase, SM5)


def test_a_missing_denoiser_fails_the_picture_not_the_sound(start):
    """UL-PIC-5: a normal failure, tried again elsewhere."""
    with pytest.raises(JobFailure) as info:
        start('render', [*GOOD, NO_DENOISER])
    assert info.value.kind == 'machine' and info.value.message == log_checks.NO_DENOISER
    start('render', [*GOOD, NO_DENOISER], kind='audio')


def test_videos_are_one_warning(start):
    """UL-PIC-6: the render counts as done."""
    text, = start('render', [*GOOD, CANNOT_PLAY.format('file://C:/a/Intro.mp4')]).warnings()
    assert 'Intro.mp4' in text and 'Linux' in text
    assert start('warmup', [*GOOD, CANNOT_PLAY.format('Intro.mp4')]).warnings() == ()


def test_a_sound_plugin_that_was_not_loaded_refuses_the_sound(start):
    """UL-SND-1: judged on the sound render alone."""
    lines = [*SM6, *NO_PLUGIN]
    with pytest.raises(Refused, match='sound plugin Mine'):
        start('render', lines, values=WITH_PLUGIN, kind='audio')
    start('render', lines, values=WITH_PLUGIN)
    start('warmup', lines, values=WITH_PLUGIN, kind='audio')
    start('render', [*SM6, 'LogAudio: Display: Audio Reverb Plugin: Mine'], values=WITH_PLUGIN, kind='audio')


def test_on_windows_no_log_is_read(start):
    """UL-WIN-1: no log file at all, and the start counts."""
    start('render', None, values=None)
    start('warmup', None, values=None)
    with pytest.raises(JobFailure, match='could not be read'):
        start('render', None)


def test_a_refused_memory_test_never_becomes_a_measurement(tmp_path):
    """UL-PIC-4: also after the card was full."""
    failure = Refused('No good.')
    flow = failing_flow(tmp_path, [launch(tmp_path, 'render', 24000)], failure=failure)
    assert pilot.saturated(flow.runner.runs)
    with pytest.raises(Refused) as info:
        flow.run()
    assert info.value is failure
