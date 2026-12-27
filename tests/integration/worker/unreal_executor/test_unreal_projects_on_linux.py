# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A project on a Linux worker, from the claim to what the manager is told (#755).

A project this computer cannot render ends before any start; that part needs no
engine and runs on every system. A picture that is not the project's shows in
the log of a start, so that part runs the fake engine on Windows under Linux's
rules (``_vulkan_world``).
"""
import sys
import threading
from types import SimpleNamespace

import pytest

from sethlans_worker_agent import api_handler, job_report
from sethlans_worker_agent.cards import unreal_cards
from sethlans_worker_agent.unreal_executor import adapter_log, capabilities, refused_projects
from sethlans_worker_agent.unreal_executor.windows_values import log_checks, target_settings
from tests._unreal_system import LINUX, pin_system
from tests._unreal_worker_state import enable_unreal
from tests.integration.worker.unreal_executor._harness import summary
from tests.integration.worker.unreal_executor._real_projects import NoEngineHarness, ProjectHarness
from tests.integration.worker.unreal_executor._vulkan_world import RIGHT, World, linux_rules
from tests.unit.worker.unreal.windows_values._projects import RENDERER, SM6
from tests.unit.worker.unreal.windows_values.test_log_checks import RT_OFF, RT_ON, SHADERS_ON
from tests.unit.worker.unreal.windows_values.test_log_checks import SM6 as SM6_LINES

OLD_SHADERS = '[/Script/WindowsTargetPlatform.WindowsTargetSettings]\n-D3D12TargetedShaderFormats=PCD3D_SM6\n'
TARGET = '[/Script/LinuxTargetPlatform.LinuxTargetSettings]:'
on_windows = pytest.mark.skipif(sys.platform != 'win32', reason='Job Objects, Windows command lines')


@pytest.fixture(autouse=True)
def _clean():
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()   # with the refused projects
    yield
    unreal_cards.reset_for_tests()
    adapter_log.reset_for_tests()


def told_the_manager(monkeypatch, job, result) -> dict:
    """The body of the one status report the worker sends for ``result``."""
    sent = []
    monkeypatch.setattr(api_handler, 'update_job_status', lambda job_id, payload: sent.append((job_id, payload)) or True)
    processor = SimpleNamespace(_recent_jobs_lock=threading.Lock(), _recent_jobs=[])
    job_report.report_result(job, result, processor)
    (job_id, payload), = sent
    assert job_id == job['id']
    return payload


def reported_assets(monkeypatch) -> list:
    """``refused_assets`` of the next heartbeat's Unreal report."""
    with monkeypatch.context() as patch:
        enable_unreal(patch)
        return capabilities.snapshot()['refused_assets']


@pytest.mark.parametrize('kind', ['render', 'pilot'])
def test_a_project_linux_cannot_render_is_refused_before_any_start(tmp_path, monkeypatch, kind):
    """UL-PIC-2, UL-PIC-4: reported as refused with the reason, not claimed again, named in the next heartbeat."""
    if sys.platform == 'win32':
        linux_rules(monkeypatch, needs_windows_values=True)
    else:
        pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(NoEngineHarness, 'engine_ini', OLD_SHADERS)
    h = NoEngineHarness(tmp_path, monkeypatch)
    job = h.job(51, kind=kind)
    assert reported_assets(monkeypatch) == []
    reservation = h.executor.try_reserve(job)
    assert reservation is not None
    result = h.run(job, reservation)

    told = told_the_manager(monkeypatch, job, result)
    assert (told['status'], told['failure_kind']) == ('ERROR', 'refused')
    assert told['error_message'].endswith(target_settings.OLD_SHADER_MODEL)
    assert summary(result)['refused'] == target_settings.OLD_SHADER_MODEL
    manager = h.manager
    assert not (h.starts() or manager.memory_reports or manager.uploads or manager.releases or manager.pilot_bodies)
    assert h.executor.try_reserve(h.job(52)) is None and h.token_free()
    assert reported_assets(monkeypatch) == [12]


def _world(tmp_path, monkeypatch, *lines):
    monkeypatch.setattr(ProjectHarness, 'engine_ini', SM6 + 'AudioSampleRate=44100\n' + RENDERER + 'r.RayTracing=True\n')
    return World(tmp_path, monkeypatch, RIGHT, harness=ProjectHarness, windows_values=True,
                 picture=[line.partition(']')[2].partition(']')[2] or line for line in lines])


@on_windows
def test_a_project_that_looks_the_same_is_rendered_with_its_windows_values(tmp_path, monkeypatch):
    """UL-PIC-1, UL-PIC-3, UL-PIC-7: every start has them in its one engine token."""
    world = _world(tmp_path, monkeypatch, *SM6_LINES, RT_ON, SHADERS_ON)
    result = world.run(world.h.job(53))
    assert result.success, result.error_message
    starts = world.h.starts()
    assert len(starts) == 3
    for args in starts:
        token, = [arg for arg in args if arg.startswith('-ini:Engine:')]
        assert f'{TARGET}+TargetedRHIs=SF_VULKAN_SM6' in token and f'{TARGET}AudioSampleRate=44100' in token
    assert 'AudioSampleRate=44100' in summary(result)['windows_values']
    assert world.h.manager.uploads and world.h.manager.memory_reports


@on_windows
@pytest.mark.parametrize('kind', ['render', 'pilot'])
def test_a_wrong_picture_line_refuses_the_job_and_keeps_the_project(tmp_path, monkeypatch, kind):
    """UL-PIC-3, UL-PIC-4: at the warm-up, on the right card; nothing is delivered and no memory figure is sent."""
    world = _world(tmp_path, monkeypatch, *SM6_LINES, RT_OFF)
    job = world.h.job(54, kind=kind)
    result = world.run(job)
    told = told_the_manager(monkeypatch, job, result)
    assert (told['status'], told['failure_kind']) == ('ERROR', 'refused')
    assert told['error_message'].endswith(log_checks.NO_RAY_TRACING.format(reason=' (not supported by current RHI)'))
    assert summary(result)['card_proof'] == 'log+memory' and 'render.1.log' not in world.logs()
    manager = world.h.manager
    assert not (manager.memory_reports or manager.uploads or manager.releases or manager.pilot_bodies or world.alerts)
    assert not refused_projects.count(refused_projects.SYSTEM) and reported_assets(monkeypatch) == []
