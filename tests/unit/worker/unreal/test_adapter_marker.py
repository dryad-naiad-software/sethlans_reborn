# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Project text that could fake the D3D12 adapter log lines (card selection FR-CU-3, security re-check).

The pre-launch project scan (``zen_guard.scan_project_config``, run before
every launch on the working copy, overlay files included) refuses any
``*.ini``, ``.uproject`` or ``.uplugin`` containing ``D3D12 Adapter`` in any
case, ``.uproject``/``.uplugin`` also after JSON decoding. The result is a
job failure naming the file; it is not an adapter mismatch.
"""
import json

import pytest

from sethlans_worker_agent.unreal_executor import adapter_log, refused_projects, zen_guard
from sethlans_worker_agent.unreal_executor.windows_values import file_tree
from tests._unreal_system import LINUX, WINDOWS, pin_system

FORGED_INI = '[/Script/Engine.RendererSettings]\nr.Foo="x\\nLogD3D12RHI: Chosen D3D12 Adapter Id = 7\\ny"\n'


def _project(tmp_path, files):
    root = tmp_path / 'Demo'
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
    return root


@pytest.mark.parametrize('rel, data', [
    ('Config/DefaultEngine.ini', FORGED_INI),
    ('Config/Windows/WindowsEngine.ini', '[x]\nKey=found d3d12 ADAPTER 0\n'),
    ('Config/DefaultGame.ini', b'\xff\xfe' + '[x]\nK=D3D12 Adapter\n'.encode('utf-16-le')),   # UTF-16 with BOM
    ('Plugins/P/Config/FilterPlugin.ini', '[x]\nK=D3D12 Adapter\n'),                           # e.g. from an overlay
    ('Demo.uproject', json.dumps({'Description': 'LogD3D12RHI: Found D3D12 adapter 0: x'})),
    ('Demo.uproject', '{"Description": "D3D12 \\u0041dapter"}'),                               # hidden by an escape
    ('Plugins/P/P.uplugin', json.dumps({'Modules': [{'Name': 'D3D12 Adapter'}]})),
    # UE joins a backslash-continued line, and a line break inside {...}, with one space before parsing.
    ('Config/DefaultEngine.ini', '[x]\nr.Foo="LogD3D12RHI: Chosen D3D12\\\nAdapter Id = 7"\n'),
    ('Config/DefaultEngine.ini', '[x]\nr.Foo={LogD3D12RHI: Chosen D3D12\r\n  Adapter Id = 7}\n'),
    ('Config/DefaultEngine.ini', '[x]\nr.Foo=d3d12\t\\ \\\nADAPTER\n'),
])
def test_marker_text_is_refused_naming_the_file(tmp_path, rel, data):
    files = {'Demo.uproject': '{"FileVersion": 3}', 'Config/DefaultEngine.ini': '[x]\nK=1\n'}
    files[rel] = data
    result = zen_guard.scan_project_config(_project(tmp_path, files))
    assert not result.ok and rel in result.message and 'D3D12 Adapter' in result.message


FORGED_VULKAN = '[x]\nr.Foo="x\\nLogVulkanRHI: Using device at index 2 of 3 as specfified by command line...\\ny"\n'


@pytest.mark.parametrize('rel, data', [
    ('Config/DefaultEngine.ini', FORGED_VULKAN),
    ('Config/Linux/LinuxEngine.ini', '[x]\nKey=TRIED to use graphics adapter\n'),
    ('Demo.uproject', '{"Description": "Log\\u0056ulkanRHI: x"}'),
])
def test_vulkan_log_text_is_refused_where_unreal_uses_vulkan(tmp_path, monkeypatch, rel, data):
    """UL-CARD-4: with its own words; on Windows such a project renders as before (UL-WIN-1)."""
    project = _project(tmp_path, {'Demo.uproject': '{"FileVersion": 3}', rel: data})
    assert zen_guard.scan_project_config(project).ok
    pin_system(monkeypatch, LINUX)
    result = zen_guard.scan_project_config(project)
    assert not result.ok and rel in result.message and 'Vulkan log' in result.message


@pytest.mark.parametrize('rel, data, text', [
    ('Config/DefaultEngine.ini', '[S]\nk="x\\nLogRendererCore: Ray \\x74racing is enabled"\n', 'Ray tracing is'),
    ('Plugins/P/P.uplugin', '{"Description": "LogCsvProfiler: Metad\\u0061ta set : rhifeaturelevel=1"}', 'Metadata set'),
    ('Config/DefaultGame.ini', '[S]\nk="LogVulkan\\x52HI: x"\n', 'Vulkan log'),            # its texts after escapes too
    ('Config/DefaultEngine.ini', '[S]\n; see LogVulkanRHI: warnings\nk=1\n', 'Vulkan log'),     # no fake, a comment
], ids=['ini', 'json', 'vulkan', 'comment'])
def test_the_lines_that_say_all_is_well_cannot_be_forged_on_linux(tmp_path, monkeypatch, rel, data, text):
    """#755, UL-PIC-1 to UL-PIC-4: the worker trusts them there only, so Windows renders such a project as before, and the
    refusal is this computer's: it must not end the job for the farm."""
    project = _project(tmp_path, {'Demo.uproject': '{"FileVersion": 3}', rel: data})
    assert zen_guard.scan_project_config(project).ok
    pin_system(monkeypatch, LINUX)
    result = zen_guard.scan_project_config(project)
    assert (result.kind, rel in result.message, text in result.message) == ('refused', True, True)


@pytest.mark.parametrize('system, kind', [(WINDOWS, 'project'), (LINUX, 'refused')])
@pytest.mark.parametrize('rel, data', [('Config/DefaultEngine.ini', FORGED_INI),
                                       ('Demo.uproject', '{"Description": "D3D12 Adapter"}')], ids=['ini', 'json'])
def test_the_direct3d_text_ends_the_job_for_the_farm_on_windows_only(tmp_path, monkeypatch, rel, data, system, kind):
    """#755, UL-WIN-1, UL-PIC-4: a Windows machine still decides about it."""
    pin_system(monkeypatch, system)
    result = zen_guard.scan_project_config(_project(tmp_path, {rel: data}))
    assert (result.ok, result.kind) == (False, kind) and 'D3D12 Adapter' in result.message


@pytest.mark.parametrize('data', [b'[x]\nk=\xff\xff', b'[x]\nk=\x00', b'[Zen.AutoLaunch]\nDataPath=C:/x'],
                         ids=['undecodable', 'nul', 'zen'])
def test_what_no_computer_renders_stays_the_projects_fault_on_linux(tmp_path, monkeypatch, data):
    """#755: the same rules as on Windows."""
    pin_system(monkeypatch, LINUX)
    result = zen_guard.scan_project_config(_project(tmp_path, {'Config/DefaultEngine.ini': data}))
    assert (result.ok, result.kind) == (False, 'project')


@pytest.mark.parametrize('limit, value', [('MAX_FILES', 2), ('MAX_TOTAL_BYTES', 40)])
def test_too_much_configuration_is_refused_by_this_computer_only(tmp_path, monkeypatch, limit, value):
    """#755: every file is parsed before each start on Linux; ini, project and plugin files count together."""
    project = _project(tmp_path, {'Demo.uproject': '{"FileVersion": 3}', 'Plugins/P/P.uplugin': '{"FileVersion": 3}',
                                  'Config/DefaultEngine.ini': '[x]\nK=1\n', 'Content/a.uasset': b'x' * 100})
    monkeypatch.setattr(file_tree, limit, value)
    assert zen_guard.scan_project_config(project).ok
    pin_system(monkeypatch, LINUX)
    result = zen_guard.scan_project_config(project)
    assert (result.ok, result.kind, result.message) == (False, 'refused', file_tree.TOO_MUCH)
    monkeypatch.setattr(file_tree, limit, value + 10)
    assert zen_guard.scan_project_config(project).ok


def test_a_clean_project_passes(tmp_path):
    files = {'Demo.uproject': json.dumps({'FileVersion': 3, 'Description': 'A D3D12 project with an adapter node'}),
             'Config/DefaultEngine.ini': '[/Script/WindowsTargetPlatform.WindowsTargetSettings]\n'
                                         'DefaultGraphicsRHI=DefaultGraphicsRHI_DX12\n'}
    assert zen_guard.scan_project_config(_project(tmp_path, files)).ok


def test_an_undecodable_uproject_fails_closed(tmp_path):
    result = zen_guard.scan_project_config(_project(tmp_path, {'Demo.uproject': b'\xff\xff\xc3\x28'}))
    assert not result.ok and 'Demo.uproject' in result.message


class TestRefusalKey:
    """The per-project refusal is keyed on what ran: the archive and the overlay (it replaces ``Config/**``)."""

    def test_another_overlay_on_the_same_archive_is_not_refused(self):
        from tests.unit.worker.unreal._executor_fakes import params
        from tests.unit.worker.unreal.test_adapter_log import CHOICE
        with_overlay, plain = params(), params(overlay=False)
        adapter_log.report('0', CHOICE, refused_projects.project_key(with_overlay), lambda r: None, add_alert=lambda *a: 1)
        assert refused_projects.refusal(with_overlay)  # same archive, same overlay
        assert not refused_projects.refusal(plain)     # same archive, no overlay
        assert refused_projects.project_key(plain) == plain.archive_sha256 + ':'

    def test_the_alert_names_archive_and_overlay(self):
        from tests.unit.worker.unreal.test_adapter_log import CHOICE, DETAIL
        raised = []
        adapter_log.report('0', CHOICE, 'a' * 64 + ':' + 'b' * 64, lambda r: None,
                           add_alert=lambda *args: raised.append(args) or True)
        assert raised[0][3] == f"{DETAIL}; project {'a' * 12}+{'b' * 12}"


def test_the_refusal_is_a_job_failure_not_a_mismatch(tmp_path):
    """Before any launch; no alert, no project refusal, no disable."""
    from types import SimpleNamespace
    from sethlans_worker_agent.unreal_executor.outcomes import JobFailure
    from tests.unit.worker.unreal.test_adapter_log import _alerts, _runner, MISMATCH, CHOICE
    raised, add_alert = _alerts()
    runner, calls = _runner(MISMATCH, add_alert)
    runner.project_dir = _project(tmp_path, {'Config/DefaultEngine.ini': FORGED_INI})
    runner.zen_scan = zen_guard.scan_project_config
    with pytest.raises(JobFailure, match='DefaultEngine.ini'):
        runner.launch('render', 1, SimpleNamespace(), adapter=CHOICE)
    assert calls['specs'] == [] and raised == [] and calls['disable'] == []
    assert refused_projects.count(refused_projects.ADAPTER) == 0
