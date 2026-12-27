# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The check of a project before the first start on Linux, and what a refusal does (#755, UL-PIC-2 to UL-PIC-8)."""
import pytest

from sethlans_worker_agent.cards import vulkan_state
from sethlans_worker_agent.cards.vulkan_map import VulkanMap
from sethlans_worker_agent.unreal_executor import (
    command, job_run, not_offered, project_check, refused_projects, system_table, zen_guard)
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, REFUSED, JobFailure, Refused
from sethlans_worker_agent.unreal_executor.summary import Summary
from sethlans_worker_agent.unreal_executor.windows_values import systems, target_settings
from sethlans_worker_agent.unreal_executor.windows_values.check import ProjectValues
from sethlans_worker_agent.unreal_executor.zen_guard import ZenGuardResult
from tests._unreal_system import LINUX, WINDOWS, pin_system

from . import _job_run_world
from ._executor_fakes import job, params
from ._linux_cards import CARD, ENTRY, GOOD_MAP
from .test_linux_command import CACHE, EDITOR, KINDS, build
from .windows_values._projects import RENDERER, SM6
from .windows_values._projects import World as Project

SM5 = '[/Script/WindowsTargetPlatform.WindowsTargetSettings]\n-D3D12TargetedShaderFormats=PCD3D_SM6\n'
CODE = {'P.uproject': {'Modules': [{'Name': 'P', 'Type': 'Runtime'}]}}
SHOTS = {'kind': 'shots', 'frame': 0}
RAY_TRACING = RENDERER + 'r.RayTracing=True\n'


@pytest.fixture(autouse=True)
def _on_linux(monkeypatch):
    pin_system(monkeypatch, LINUX)
    vulkan_state.reset_for_tests()
    refused_projects.reset_for_tests()
    yield
    vulkan_state.reset_for_tests()
    refused_projects.reset_for_tests()


@pytest.fixture()
def project(tmp_path):
    return Project(tmp_path)


def check(project, kind='render', summary=None, card_key=CARD, **more):
    return project_check.before_start(params(kind=kind, **more), project.engine_root, project.uproject, card_key,
                                      summary or Summary())


def refused(call, *args, **kwargs):
    with pytest.raises(Refused) as info:
        call(*args, **kwargs)
    assert info.value.kind == REFUSED
    return info.value.message


def test_on_windows_nothing_is_read_and_nothing_changes(monkeypatch, tmp_path):
    """UL-WIN-1."""
    pin_system(monkeypatch, WINDOWS)
    summary, ctx = Summary(), command.context_for('C:\\UE\\x.exe', 'C:\\cache', 8668)
    before = summary.text()
    values = project_check.before_start(params(), tmp_path / 'none', tmp_path / 'none.uproject', CARD, summary)
    assert values is None and project_check.with_values(ctx, values) is ctx and summary.text() == before


def test_every_system_that_needs_the_values_can_be_checked():
    """#755: the table decides, and each such record has its config names; both use one section name."""
    wanted = {record.name for record in system_table.RECORDS.values() if record.needs_windows_values}
    assert wanted == set(systems.TARGETS)
    assert systems.LINUX.target_settings == system_table.LINUX_TARGET_SETTINGS == system_table.LINUX.engine_settings[0][0]


@pytest.mark.parametrize('kind', KINDS)
def test_every_start_carries_the_values(project, kind):
    """UL-PIC-7: in the one engine token, after the farm's own; an empty name (a plugin only Linux names) is accepted."""
    project.project({'Config/DefaultEngine.ini': SM6 + f'AudioSampleRate=44100\n[{system_table.LINUX_TARGET_SETTINGS}]\n'
                                                       'ReverbPlugin=Mine\n'})
    summary = Summary()
    values = check(project, summary=summary)
    ctx = project_check.with_values(command.context_for(EDITOR, CACHE, 8668, graphics_adapter=2), values)
    token, = [arg for arg in build(kind, ctx).args if arg.startswith('-ini:Engine:')]
    entries = token.split(',')
    section = f'[{system_table.LINUX_TARGET_SETTINGS}]:'
    assert entries[2] == section + '+TargetedRHIs=SF_VULKAN_SM6'
    assert {section + 'AudioSampleRate=44100', section + 'ReverbPlugin='} <= set(entries[3:])
    assert 'AudioSampleRate=44100' in summary.get('windows_values')


def test_a_project_its_files_rule_out_is_refused_until_the_restart(project):
    """UL-PIC-2, UL-PIC-4: no other job of it is taken, the report names it, its shots can still be listed."""
    project.project({'Config/DefaultEngine.ini': SM5})
    assert refused(check, project, asset=dict(job()['asset'], id=12)) == target_settings.OLD_SHADER_MODEL
    assert refused_projects.refusal(params(kind='pilot')) == refused_projects.REASONS[refused_projects.SYSTEM]
    assert refused_projects.refusal(params(**SHOTS)) == ''
    assert refused_projects.refusal(params(overlay=False)) == ''     # another overlay is another project
    assert not_offered.refused_assets() == (12,) and refused_projects.count(refused_projects.SYSTEM) == 1
    assert check(project, **SHOTS).entries == ()


def test_code_without_a_build_refuses_the_shots_too_and_the_other_reasons_are_told(project):
    """UL-PIC-5: the first reason is the job's, the others are warnings in its summary."""
    project.project({**CODE, 'Config/DefaultEngine.ini': SM5})
    summary = Summary()
    assert 'its own code' in refused(check, project, summary=summary)
    assert target_settings.OLD_SHADER_MODEL in summary.warnings()
    assert 'its own code' in refused(check, project, **SHOTS)


def test_the_driver_of_one_card_does_not_refuse_the_project(project):
    """UL-PIC-3: another card of this computer may have another driver; the newest card map says which one this is."""
    project.project({'Config/DefaultEngine.ini': SM6 + RAY_TRACING})
    assert check(project).ray_tracing is True                        # no map yet: the log will tell
    vulkan_state.note(GOOD_MAP, 0.0)
    assert check(project).ray_tracing is True and check(project, card_key=None).ray_tracing is True
    vulkan_state.note(VulkanMap((ENTRY._replace(driver_version=25 << 22),)), 1.0)
    assert 'Mesa 25.0.0' in refused(check, project)
    assert not refused_projects.count(refused_projects.SYSTEM) and refused_projects.refusal(params()) == ''


def test_a_file_that_cannot_be_read_is_the_computers_fault(project, monkeypatch):
    """#755: the job failed, and the project is not blamed."""
    def closed(*args):
        raise PermissionError(13, 'closed')
    monkeypatch.setattr('sethlans_worker_agent.unreal_executor.windows_values.file_tree.os.open', closed)
    with pytest.raises(JobFailure) as info:
        check(project)
    assert info.value.kind == MACHINE and 'cannot be read (PermissionError)' in info.value.message
    assert not refused_projects.count(refused_projects.SYSTEM)


def test_a_log_text_in_the_project_is_refused_here_and_reported(project):
    """#755, UL-PIC-4: from the guard to the next heartbeat, and no word to the farm that the project is at fault."""
    project.project({'Config/DefaultEngine.ini': SM6 + '; see LogVulkanRHI: warnings\n'})
    guard = zen_guard.scan_project_config(project.folder)
    failure = project_check.guard_failure(guard, params(asset=dict(job()['asset'], id=12)))
    assert isinstance(failure, Refused) and failure.kind == REFUSED and 'Vulkan log' in failure.message
    assert not_offered.refused_assets() == (12,) and refused_projects.refusal(params())


@pytest.mark.parametrize('kind', [MACHINE, 'project', REFUSED])
def test_the_guard_keeps_its_kind_and_a_refusal_counts(kind):
    """#755: a project too large to check here is refused like any other."""
    failure = project_check.guard_failure(ZenGuardResult(error='no', kind=kind), params())
    assert (failure.kind, failure.message, isinstance(failure, Refused)) == (kind, 'no', kind == REFUSED)
    assert refused_projects.count(refused_projects.SYSTEM) == (kind == REFUSED)


@pytest.mark.parametrize('kind', ['render', 'pilot'])
def test_the_job_ends_refused_without_a_start_or_a_memory_report(tmp_path, monkeypatch, kind):
    """UL-PIC-4: one failure kind, the reason in the summary, and a later claim of the project is handed back."""
    world = _job_run_world.World(tmp_path, monkeypatch, kind=kind)
    reports = []
    monkeypatch.setattr(job_run.memory_report, 'send', lambda run: reports.append(run))
    monkeypatch.setattr(project_check, '_read', lambda *args: ProjectValues(refusals=('No good.',)))
    result = world.run()
    assert (result.success, result.released, result.failure_kind) == (False, False, 'refused')
    assert result.error_message.endswith('No good.') and 'refused=No good.' in result.stdout
    assert not reports and not hasattr(world, 'flow')
    assert world.run().released and ('release', 'local_conflict') in world.calls


def test_the_flow_gets_the_values(tmp_path, monkeypatch):
    """#755: for the command lines and for the checks of the logs."""
    world = _job_run_world.World(tmp_path, monkeypatch)
    world.flow_action = _job_run_world.png_flow
    values, seen = ProjectValues(entries=(('S', 'k', 'v'),)), []
    monkeypatch.setattr(project_check, '_read', lambda *args: values)
    monkeypatch.setattr(project_check, 'with_values', lambda ctx, found: seen.append(found))
    assert world.run().success
    assert seen == [values] and world.flow.values is values
