# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #482: the prep script's missing-plugin marker and the worker's mapping of it."""
import ast
import json
import runpy
import sys
import types
from types import SimpleNamespace

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, job_flow, missing_plugin
from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
from sethlans_worker_agent.unreal_executor.summary import Summary
from tests.unit.worker.unreal._executor_fakes import params
from tests.unit.worker.unreal.sequence.test_shots_job import _flow
from tests.unit.worker.unreal.test_ue_scripts import SCRIPT, SEQ


def run_bare(tmp_path, monkeypatch, mode):
    """The prep script against an ``unreal`` module with no attributes at all (no Movie Render Queue)."""
    monkeypatch.setitem(sys.modules, 'unreal', types.ModuleType('unreal'))
    (tmp_path / 'params.json').write_text(json.dumps({
        'schema': 1, 'job_id': 42, 'mode': mode, 'sequence': SEQ, 'result_path': str(tmp_path / 'result.json'),
        'scripts_dir': str(job_dir.SCRIPTS_SOURCE)}), encoding='utf-8')
    monkeypatch.setenv('SETHLANS_UE_JOB_PARAMS', str(tmp_path / 'params.json'))
    with pytest.raises(Exception):  # the script re-raises whatever failed it
        runpy.run_path(SCRIPT, run_name='sethlans_prep')
    return json.loads((tmp_path / 'result.json').read_text(encoding='utf-8'))


@pytest.mark.parametrize('mode', ['prepare', 'list_shots'])
def test_script_fails_with_the_marker_before_any_other_unreal_call(tmp_path, monkeypatch, mode):
    """Issue #482: without ``MoviePipelineQueue`` the error is the marker (another call would raise)."""
    result = run_bare(tmp_path, monkeypatch, mode)
    assert result['ok'] is False and result['error'] == missing_plugin.MARKER


def test_the_two_copies_of_the_marker_match():
    """Issue #482: the script's text and the worker's constant are separate copies and must be equal."""
    tree = ast.parse(open(SCRIPT, encoding='utf-8').read())
    values = [node.value.value for node in tree.body if isinstance(node, ast.Assign)
              and any(getattr(t, 'id', '') == 'MISSING_PLUGIN' for t in node.targets)]
    assert values == [missing_plugin.MARKER]


def test_prep_maps_the_marker_to_the_message(tmp_path, monkeypatch):
    """Issue #482: ``UeFlow.prep`` raises the project message for the marker, and other errors pass through."""
    def prep(error):
        job = SimpleNamespace(params=tmp_path / 'params.json', prep_result=tmp_path / 'prep_result.json',
                              scripts=tmp_path / 'scripts',
                              output=tmp_path / 'output', script=lambda name: tmp_path / 'scripts' / name,
                              log=lambda phase, attempt: tmp_path / f'{phase}.{attempt}.log')
        job.prep_result.write_text(json.dumps({'ok': False, 'error': error}), encoding='utf-8')
        out = SimpleNamespace(wall_s=1.0, exit_code=0, quit_forced=False, fatal_rule=None, rule_counts={})
        runner = SimpleNamespace(project_dir=None, launch=lambda *a, **k: SimpleNamespace(outcome=out))
        monkeypatch.setattr(job_flow.render_check, 'check_prep', lambda outcome: None)
        flow = job_flow.UeFlow(params(), SimpleNamespace(), job, runner, Summary(),
                               SimpleNamespace(build_prep=lambda *args: 'launch'), None, 'Demo.uproject',
                               SimpleNamespace())
        with pytest.raises(JobFailure) as exc:
            flow.prep()
        return exc.value.message
    assert prep(missing_plugin.MARKER) == missing_plugin.message(None)
    assert prep('Something else failed.') == 'Something else failed.'


def test_shots_discovery_maps_the_marker_to_the_message(tmp_path):
    """Issue #482: ``ShotsFlow`` discovery raises the project message for the marker."""
    flow, _runner, _summary, _job = _flow(tmp_path, write={'ok': False, 'error': missing_plugin.MARKER})
    with pytest.raises(JobFailure) as exc:
        flow.run()
    assert exc.value.message == missing_plugin.message(None)
