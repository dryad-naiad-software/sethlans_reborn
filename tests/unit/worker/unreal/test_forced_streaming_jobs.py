# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which jobs render with texture streaming switched on by the farm (#732).

A pilot is told so by its payload (``unreal.force_texture_streaming``: ``true``); a picture or sound job by the
machine result of the card its gate chose (``streaming_forced``), so two cards of one machine can differ. The
prep then gets one more parameter; without it the parameters file is byte for byte what the builders write.
"""
import json
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import (
    audio_flow, job_flow, queue_prep, sequence_flow, sequence_prep, texture_streaming, vram_gate_check)
from sethlans_worker_agent.unreal_executor.job_params import JobDataError, validate_job_data
from sethlans_worker_agent.unreal_executor.summary import Summary
from sethlans_worker_agent.unreal_executor.vram import GpuMem
from tests.unit.worker.unreal._executor_fakes import KIND, SETTINGS, job, machine_result, params, reading
from tests.unit.worker.unreal._job_run_world import World, pilot_flow, png_flow
from tests.unit.worker.unreal.sequence._pieces import audio_data, audio_params, piece_data, piece_params

FORCE = 'unreal.force_texture_streaming'
FIELD = f'render_settings.{FORCE}'
OTHER = '1002:744c:00c8'
BIG_KEY, SMALL_KEY = 'pci:0000:41:00.0', 'pci:0000:0a:00.0'


def pilot(value=True, **settings):
    return job(kind='pilot', render_settings={**SETTINGS, FORCE: value, **settings})


class TestPayload:

    def test_a_pilot_carries_it(self):
        assert validate_job_data(pilot()).seq.force_streaming is True
        assert validate_job_data(job(kind='pilot')).seq.force_streaming is False

    @pytest.mark.parametrize('value', [False, None, 1, 'true'])
    def test_only_true_is_accepted(self, value):
        with pytest.raises(JobDataError) as caught:
            validate_job_data(pilot(value))
        assert caught.value.field == FIELD

    @pytest.mark.parametrize('data', [job, piece_data, audio_data], ids=['render', 'piece', 'sound'])
    def test_any_other_job_with_it_is_refused(self, data):
        """Their word is the machine result's."""
        payload = data()
        payload['render_settings'][FORCE] = True
        with pytest.raises(JobDataError) as caught:
            validate_job_data(payload)
        assert caught.value.field == 'render_settings' and FORCE in str(caught.value)


class _Launched(Exception):
    pass


def _prep_file(tmp_path, flow_class, p, force=None):
    """The parameters file the flow writes before the prep starts, and the flow."""
    def launch(*args, **kwargs):
        raise _Launched
    (tmp_path / 'output').mkdir(exist_ok=True)
    files = SimpleNamespace(params=tmp_path / 'params.json', prep_result=tmp_path / 'prep_result.json',
                            output=tmp_path / 'output', scripts=tmp_path / 'scripts', script=lambda name: name,
                            log=lambda phase, attempt: f'{phase}.{attempt}.log')
    flow = flow_class(p, None, files, SimpleNamespace(launch=launch), Summary(),
                      SimpleNamespace(build_prep=lambda *args: None), None, 'Demo.uproject', None)
    flow.reserve_gb = lambda: 0  # a piece's disk check
    if force is not None:
        flow.force_streaming = force
    with pytest.raises(_Launched):
        flow.prep()
    return files, flow


JOBS = [(job_flow.UeFlow, params, queue_prep.prep_params),
        (job_flow.UeFlow, lambda: params(kind='pilot'), queue_prep.prep_params),
        (sequence_flow.RangeFlow, piece_params, sequence_prep.range_params),
        (audio_flow.AudioFlow, audio_params, lambda *args: sequence_prep.audio_params(*args, '.'))]


class TestParametersFile:

    @pytest.mark.parametrize('flow_class,make,build', JOBS, ids=['render', 'pilot', 'piece', 'sound'])
    def test_without_the_setting_it_is_byte_for_byte_the_builders(self, tmp_path, flow_class, make, build):
        p = make()
        files, flow = _prep_file(tmp_path, flow_class, p)
        plain = build(p, files.output, files.prep_result, files.scripts)
        assert files.params.read_bytes().replace(b'\r\n', b'\n') == json.dumps(plain, indent=1).encode()
        assert 'streaming' not in files.params.read_text(encoding='utf-8')
        assert flow.summary.get('streaming_forced') == ''

    @pytest.mark.parametrize('flow_class,make,build', [JOBS[0], *JOBS[2:]], ids=['render', 'piece', 'sound'])
    def test_with_it_exactly_one_key_more(self, tmp_path, flow_class, make, build):
        p = make()
        files, flow = _prep_file(tmp_path, flow_class, p, force=True)
        plain = build(p, files.output, files.prep_result, files.scripts)
        assert json.loads(files.params.read_text(encoding='utf-8')) == {**plain, 'force_texture_streaming': True}
        assert flow.summary.get('streaming_forced') == '1'

    def test_a_pilots_own_payload_is_enough(self, tmp_path):
        files, _flow = _prep_file(tmp_path, job_flow.UeFlow, validate_job_data(pilot()))
        assert json.loads(files.params.read_text(encoding='utf-8'))['force_texture_streaming'] is True

    def test_the_warm_up_mark_is_the_same_either_way(self, tmp_path):
        """#732: the shaders a warm-up compiles do not depend on streaming."""
        plain, forced = (_prep_file(tmp_path, job_flow.UeFlow, params(), force)[1].cvars_sha for force in (False, True))
        assert plain == forced


class TestTheGatesCard:

    def _world(self, tmp_path, monkeypatch, first_used):
        """Two card kinds in one machine: only the small card's result was measured with streaming switched on."""
        world = World(tmp_path, monkeypatch)
        world.flow_action = png_flow
        world.params = params(unreal_machine_results=[
            machine_result(9000, OTHER, 1), machine_result(8000, KIND, 2, streaming_forced=True)])
        big = GpuMem(0, 'Test 24G', 24560, first_used, None, None, BIG_KEY, card_kind=OTHER)
        small = GpuMem(1, 'Test 16G', 16303, 300, None, None, SMALL_KEY, card_kind=KIND)
        world.reading = reading(gpus=(big, small))
        return world

    @pytest.mark.parametrize('first_used,key,forced', [(300, BIG_KEY, False), (20000, SMALL_KEY, True)])
    def test_each_card_renders_the_way_it_was_measured(self, tmp_path, monkeypatch, first_used, key, forced):
        world = self._world(tmp_path, monkeypatch, first_used)
        gate = vram_gate_check.evaluate(world.params, world.reading)
        assert (gate.card_key, gate.result.streaming_forced) == (key, forced)
        assert world.run().success and world.flow.force_streaming is forced

    def test_a_pilot_keeps_what_its_payload_said(self, tmp_path, monkeypatch):
        """The gate has no result for a pilot, so nothing overwrites the flow's own value."""
        world = World(tmp_path, monkeypatch, kind='pilot')
        world.flow_action = pilot_flow
        world.run()
        assert not hasattr(world.flow, 'force_streaming')


class TestStreamingPossible:
    """#732: the prep answers for the preset, the worker for the console variables it sends."""

    def _read(self, tmp_path, p, **result):
        path = tmp_path / 'result.json'
        path.write_text(json.dumps({
            'ok': True, 'queue_asset': f'/Game/_SethlansFarm/Job{p.job_id}/Q_Job{p.job_id}', 'preset_kind': 'legacy',
            'playback_range': [0, 100], 'camera_cut_starts': [0], 'effective_cvars': {}, 'queue_jobs': 1,
            'warnings': [], 'pilot_frames': [0], **result}), encoding='utf-8')
        return queue_prep.read_result(path, p).streaming_possible

    def _pilot(self, **cvars):
        return params(kind='pilot', asset={**job()['asset'], 'project_details': {'unreal_cvar_overrides': cvars}})

    @pytest.mark.parametrize('answer,possible', [(True, True), (False, False), (1, False), ('true', False), (None, False)])
    def test_only_a_plain_yes_counts(self, tmp_path, answer, possible):
        assert self._read(tmp_path, self._pilot(), streaming_possible=answer) is possible

    @pytest.mark.parametrize('name,value,possible', [
        ('r.TextureStreaming', '0', False), ('R.texturestreaming', 'false', False), ('r.TextureStreaming', '1', True),
        ('r.TextureStreaming.Other', '0', True)])
    def test_a_project_that_switches_it_off(self, tmp_path, name, value, possible):
        assert self._read(tmp_path, self._pilot(**{name: value}), streaming_possible=True) is possible

    def test_never_from_a_second_test_and_also_from_a_render(self, tmp_path):
        assert self._read(tmp_path, validate_job_data(pilot()), streaming_possible=True) is False
        assert self._read(tmp_path, params(), streaming_possible=True) is True  # #787: it can need more than its test

    @pytest.mark.parametrize('result, possible', [
        ({}, None), ({'streaming_possible': None}, None), ({'streaming_possible': 1}, None),
        ({'streaming_possible': False}, False)])
    def test_a_render_without_a_plain_answer_is_not_known(self, tmp_path, result, possible):
        """#787: a memory test's is a no, as its result must have one."""
        assert self._read(tmp_path, params(), **result) is possible
        assert self._read(tmp_path, self._pilot(), **result) is False

    @pytest.mark.parametrize('value', ['0', '0.0', 'False'])
    def test_every_way_to_write_0(self, value):
        assert texture_streaming.project_off((('r.TextureStreaming', value),)) is True
