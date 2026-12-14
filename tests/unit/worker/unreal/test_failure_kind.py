# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""RT-12: an Unreal ERROR carries a failure kind, ``machine`` unless the same project fails the same way everywhere."""
import dataclasses
import json
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import job_processor, job_report
from sethlans_worker_agent.project_archive.errors import ArchiveError
from sethlans_worker_agent.unreal_executor import (
    job_flow, job_outcome, missing_plugin, output, queue_prep, sequence_prep, wav_check, zen_guard)
from sethlans_worker_agent.unreal_executor.delivery import Delivery, DeliveryDeps, Outcome
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, PROJECT, IsolationFailure, JobFailure
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.executors._fakes import make_result
from tests.unit.worker.unreal._executor_fakes import outcome, params
from tests.unit.worker.unreal._job_run_world import World
from tests.unit.worker.unreal.sequence.test_shots_job import _flow
from tests.unit.worker.unreal.test_phases_and_recovery import runner

GOOD = {'ok': True, 'queue_asset': '/Game/_SethlansFarm/Job42/Q_Job42', 'preset_kind': 'graph',
        'playback_range': [0, 10]}


def _caught(call):
    with pytest.raises((JobFailure, queue_prep.PrepError)) as caught:
        call()
    return caught.value.kind


# -- where a failure is raised ------------------------------------------------------------------------------------

def _prep_kind(tmp_path, monkeypatch, written, exit_code=0):
    job = SimpleNamespace(params=tmp_path / 'params.json', prep_result=tmp_path / 'prep_result.json',
                          scripts=tmp_path / 'scripts', output=tmp_path / 'output',
                          script=lambda name: tmp_path / 'scripts' / name,
                          log=lambda phase, attempt: tmp_path / f'{phase}.{attempt}.log')
    if written is not None:
        job.prep_result.write_text(json.dumps(written), encoding='utf-8')
    out = outcome(exit_code=exit_code)
    run = SimpleNamespace(outcome=out)
    flow = job_flow.UeFlow(params(), SimpleNamespace(), job, SimpleNamespace(project_dir=None, launch=lambda *a, **k: run),
                           Summary(), SimpleNamespace(build_prep=lambda *args: 'launch'), None, 'Demo.uproject',
                           SimpleNamespace())
    monkeypatch.setattr(job_flow.render_check, 'check_prep', lambda o: None)
    return _caught(flow.prep)


@pytest.mark.parametrize('written,exit_code,kind', [
    ({'ok': False, 'error': missing_plugin.MARKER}, 0, PROJECT),            # the script's missing-plugin marker
    ({'ok': False, 'error': 'Preset renders 2 layers.', 'kind': 'project'}, 0, PROJECT),   # a tagged prep failure
    (dict(GOOD, queue_asset='/elsewhere'), 0, PROJECT),                     # an invalid field
    ({'ok': False, 'error': 'Preset renders 2 layers.'}, 0, MACHINE),       # no tag
    ({'ok': False}, 0, MACHINE),                                            # "without an error message"
    (None, 0, MACHINE),                                                     # no readable result
    (None, 3, MACHINE),                                                     # UE exited with no result
])
def test_prep_result_kinds(tmp_path, monkeypatch, written, exit_code, kind):
    """RT-12: the prep result maps to project only for the marker, a tagged failure or an invalid field."""
    assert _prep_kind(tmp_path, monkeypatch, written, exit_code) == kind


def test_a_cvar_override_and_a_pilot_check_are_machine_failures(tmp_path, monkeypatch):
    """RT-12: the engine install's ini beats the farm's CVar (machine); a pilot-only check is machine."""
    monkeypatch.setattr(job_flow.cvars, 'check_effective', lambda *a: ('CVar x is 1, not 2.', []))
    assert _prep_kind(tmp_path, monkeypatch, dict(GOOD, effective_cvars={})) == MACHINE
    assert _caught(lambda: queue_prep.parse_result(dict(GOOD, pilot_frames=[]), '/Game/_SethlansFarm/Job42', True,
                                                   '/Game/S')) == MACHINE


@pytest.mark.parametrize('written,exit_code,kind', [
    ({'ok': False, 'error': missing_plugin.MARKER}, 0, PROJECT),
    ({'ok': False, 'error': 'No shot track.', 'kind': 'project'}, 0, PROJECT),
    ({'ok': True}, 0, PROJECT),                  # an invalid discovery result
    ({'ok': False, 'error': 'Engine fault.'}, 0, MACHINE),
    (None, 0, MACHINE),                          # no readable result
])
def test_shot_discovery_kinds(tmp_path, written, exit_code, kind):
    """RT-12: discovery is project for the marker, a tagged failure or an invalid result, else machine."""
    flow = _flow(tmp_path, write=written, exit_code=exit_code)[0]
    assert _caught(flow.run) == kind


def test_the_audio_job_frame_rate_reread_is_machine():
    """RT-12: a bad ``frame_rate`` in the audio prep result is not the project's."""
    assert _caught(lambda: sequence_prep.frame_rate({'frame_rate': 'x'})) == MACHINE


def test_the_missing_plugin_log_rule_is_project():
    """RT-12: #482 from the launch log."""
    failure = missing_plugin.failure_for({missing_plugin.RULE_NAME: 1}, None)
    assert failure.kind == PROJECT


def test_output_in_a_subdirectory_is_project_other_output_faults_are_machine(tmp_path):
    """RT-12: preset path tokens in a subdirectory are the project's; a missing or doubled output is not."""
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'a.png').write_bytes(b'x')
    assert _caught(lambda: output.collect_single(tmp_path)) == PROJECT
    (tmp_path / 'sub' / 'a.png').unlink()
    assert _caught(lambda: output.collect_single(tmp_path)) == MACHINE
    (tmp_path / 'sub' / 'a.wav').write_bytes(b'x')
    assert _caught(lambda: wav_check.collect(tmp_path)) == PROJECT


# -- the Zen/DDC guard ---------------------------------------------------------------------------------------------

def _scan(tmp_path, files):
    for rel, data in files.items():
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_bytes(data)
    return zen_guard.scan_project_config(tmp_path)


@pytest.mark.parametrize('files', [
    {'Config/DefaultEngine.ini': b'[Zen.AutoLaunch]\nDataPath=D:\\elsewhere\n'},   # a guard hit
    {'Config/DefaultEngine.ini': b'\xff\xff\xc3\x28'},                                # a decode failure
    {'Config/DefaultEngine.ini': b'a\x00b'},                                           # a forbidden character
    {'Config/DefaultEngine.ini': b'x' * (zen_guard.MAX_INI_BYTES + 1)},               # too large
    {'Config/DefaultEngine.ini': b'[x]\nK=D3D12 Adapter\n'},   # the adapter marker
], ids=['hit', 'decode', 'forbidden', 'oversize', 'adapter'])
def test_the_guard_content_refusals_are_project(tmp_path, files):
    """RT-12: the project's own ini files turn on a shared DDC the farm refuses."""
    result = _scan(tmp_path, files)
    assert not result.ok and result.kind == PROJECT


def test_an_oserror_in_the_guard_is_machine_not_a_content_error(tmp_path, monkeypatch):
    """RT-12: a file that cannot be opened is this machine's file system, not "cannot be decoded"."""
    (tmp_path / 'a.ini').write_bytes(b'[x]\n')

    def broken(*args, **kwargs):
        raise PermissionError('denied')
    monkeypatch.setattr(zen_guard, 'open', broken, raising=False)
    result = zen_guard.scan_project_config(tmp_path)
    assert not result.ok and result.kind == MACHINE and 'cannot be decoded' not in result.error
    monkeypatch.setattr(zen_guard.fs_safe, 'walk_tree', broken)
    assert zen_guard.scan_project_config(tmp_path).kind == MACHINE


def test_the_first_launch_guard_carries_its_kind_and_a_later_one_is_machine(tmp_path, monkeypatch):
    """RT-12: ``ZenGuardResult.kind`` reaches the job's result; the guard before a later launch is always machine."""
    world = World(tmp_path, monkeypatch)
    deps = world.deps()
    for kind in (PROJECT, MACHINE):
        scan = zen_guard.ZenGuardResult(error='Project config file a.ini cannot be decoded.', kind=kind)
        monkeypatch.setattr(world, 'deps', lambda scan=scan: dataclasses.replace(deps, zen_scan=lambda path: scan))
        assert world.run().failure_kind == kind
    later, _calls = runner()
    later.project_dir = tmp_path
    later.zen_scan = lambda path: zen_guard.ZenGuardResult(error='x', kind=PROJECT)
    with pytest.raises(IsolationFailure) as caught:
        later.launch('warmup', 1, SimpleNamespace())
    assert caught.value.kind == MACHINE


# -- carrying the kind to the report -----------------------------------------------------------------------------

def test_outcome_for_carries_the_kind_of_a_job_failure_only():
    """RT-12: a ``JobFailure`` gives its kind; every other expected error is machine."""
    def kind(exc):
        return job_outcome.outcome_for(exc, lambda: '', Summary(), lambda reason: None).failure_kind
    assert kind(JobFailure('x', PROJECT)) == PROJECT and kind(JobFailure('x')) == MACHINE
    assert kind(ArchiveError('x')) == MACHINE


def test_deliver_puts_the_kind_on_the_result_and_other_failures_are_machine():
    """RT-12: ``Delivery.deliver`` passes the outcome's kind to the ``RenderResult``."""
    deps = DeliveryDeps(release_job=None, mark_unreachable=None, upload=lambda *a: False, report_pilot=None,
                        report_shots=None, upload_frame=None, report_piece=None, upload_sound=None)
    delivery = Delivery(params(), deps, Summary(), after_report=None)
    assert delivery.deliver(Outcome('error', 'x', failure_kind=PROJECT), True).failure_kind == PROJECT
    assert delivery.deliver(Outcome('error', 'x'), True).failure_kind == MACHINE
    assert delivery.deliver(Outcome('success'), False).failure_kind == MACHINE


@pytest.mark.parametrize('overrides,upload,sent', [
    ({'success': False, 'failure_kind': PROJECT}, True, PROJECT),
    ({'success': False, 'failure_kind': MACHINE}, True, MACHINE),
    ({'success': False}, True, None),                                            # Blender never sets it
    ({'failure_kind': PROJECT, 'output_path': '/no/such.png'}, True, None),      # an output error is machine
])
def test_report_result_sends_the_kind_only_for_an_error_with_a_kind(mocker, overrides, upload, sent):
    """RT-12: ``failure_kind`` rides an ERROR report with no output error."""
    mocker.patch('sethlans_worker_agent.api_handler.upload_render_output', return_value=upload)
    patch = mocker.patch('sethlans_worker_agent.api_handler.update_job_status', return_value=True)
    job_report.report_result({'id': 4, 'name': 'F'}, make_result(error_message='boom', **overrides), job_processor)
    payload = patch.call_args.args[1]
    assert payload['status'] == 'ERROR' and payload.get('failure_kind') == sent


def test_an_upload_failure_sends_no_kind(mocker, tmp_path):
    """RT-12: an upload failure is a machine failure, sent with no field."""
    out = tmp_path / 'f.png'
    out.write_bytes(b'png')
    mocker.patch('sethlans_worker_agent.api_handler.upload_render_output', return_value=False)
    patch = mocker.patch('sethlans_worker_agent.api_handler.update_job_status', return_value=True)
    job_report.report_result({'id': 4, 'name': 'F'}, make_result(output_path=str(out), failure_kind=MACHINE),
                             job_processor)
    assert 'failure_kind' not in patch.call_args.args[1]
