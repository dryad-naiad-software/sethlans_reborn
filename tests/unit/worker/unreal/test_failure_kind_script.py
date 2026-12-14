# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""RT-12: the prep script tags only the project's own failures with ``kind: "project"`` in its result."""
import importlib.util
import sys

import pytest

from sethlans_worker_agent.unreal_executor import job_dir, missing_plugin
from tests.unit.worker.unreal import _ue_stub as ue
from tests.unit.worker.unreal.test_missing_plugin_flows import run_bare
from tests.unit.worker.unreal.test_ue_scripts import PRESET, SEQ, poc_assets, run


def test_the_missing_plugin_marker_is_a_project_failure(tmp_path, monkeypatch):
    """RT-12: the same project lacks Movie Render Queue on every machine."""
    result = run_bare(tmp_path, monkeypatch, 'prepare')
    assert result['error'] == missing_plugin.MARKER and result['kind'] == 'project'


def _shot_assets(time_scale):
    shot = ue.shot(0, 100, [(0, 100)], time_scale=time_scale)
    return {PRESET: ue.graph(), SEQ: ue.Sequence(0, 100, [ue.MovieSceneCinematicShotTrack([shot])])}


@pytest.mark.parametrize('kwargs', [
    {'assets': poc_assets(subgraphs=['/Game/Sub'])},   # a preset check
    {'assets': poc_assets(), 'frame': 1150},           # a frame check
    {'assets': {PRESET: ue.graph(), SEQ: ue.Sequence(0, 400, [])}, 'mode': 'list_shots'},  # a ShotsError of the discovery
    {'assets': _shot_assets(ue.TimeWarp(play_rate=2.0)), 'mode': 'list_shots'},            # a time scale other than 1
], ids=['preset', 'frame', 'shots-error', 'time-scale'])
def test_a_project_failure_is_tagged(tmp_path, monkeypatch, kwargs):
    """RT-12: one case per class of ``project=True`` site and the module error classes."""
    result, error, _world = run(tmp_path, monkeypatch, **kwargs)
    assert error is not None and result['ok'] is False and result['kind'] == 'project'


@pytest.mark.parametrize('kwargs', [
    {'assets': {}},                                    # "<what> <path> not found."
    {'assets': poc_assets(), 'existing_root': True},   # "Package root ... already exists."
    {'assets': poc_assets(), 'scripts_dir': '/no/such/folder'},  # a module that does not load
    {'assets': poc_assets(), 'duplicate_fails': True},           # "Could not duplicate the preset."
    {'assets': {PRESET: ue.graph(), SEQ: object()}},             # any other exception: the error_text fallback
    {'assets': _shot_assets(ue.TimeWarp(broken=True)), 'mode': 'list_shots'},  # an instance-level project = False
], ids=['not-found', 'root-exists', 'module-load', 'duplicate', 'other-exception', 'time-scale-unreadable'])
def test_a_failure_that_may_depend_on_the_machine_has_no_tag(tmp_path, monkeypatch, kwargs):
    """RT-12: the narrow rule: any doubt writes no ``kind`` (the worker reads that as ``machine``)."""
    result, error, _world = run(tmp_path, monkeypatch, **kwargs)
    assert error is not None and result['ok'] is False and 'kind' not in result


def _load(name):
    spec = importlib.util.spec_from_file_location(name, job_dir.SCRIPTS_SOURCE / (name + '.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_module_errors_are_project_except_a_missing_engine_name(monkeypatch):
    """RT-12: ``ShotsError``, ``EditsError`` and ``AudioEditsError`` carry ``project``; Unreal lacking a property or
    library is the engine's, not the project's."""
    monkeypatch.setitem(sys.modules, 'unreal', ue.make_unreal({'assets': {}}))
    shots, edits, audio = (_load(n) for n in ('sethlans_shots', 'sethlans_sequence_edits', 'sethlans_audio_edits'))
    assert shots.ShotsError.project is True and edits.EditsError.project is True
    assert audio.AudioEditsError.project is True
    with pytest.raises(edits.EditsError) as missing:
        edits.prop(object(), 'no_such_property')
    assert missing.value.project is False
