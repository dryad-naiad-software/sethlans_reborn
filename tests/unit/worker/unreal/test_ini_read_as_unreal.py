# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The checks of a project's settings see the sections, keys and values Unreal sees (#771).

Unreal joins lines, drops comments and braces and decodes quoted values
(``ini_text``). The Zen/DDC guard and the search for the text of the graphics
card's log lines look at that as well, on every system, and refuse all they
refused before.
"""
import pytest

from sethlans_worker_agent.unreal_executor import adapter_marker, ini_text, profile_config, user_state, zen_guard
from sethlans_worker_agent.unreal_executor.windows_values import file_tree, forged_lines
from tests._unreal_system import LINUX, WINDOWS, pin_system

EDITOR = '[/Script/UnrealEd.EditorSettings]\n'
ENGINE_INI = 'Config/DefaultEngine.ini'


@pytest.fixture(params=[WINDOWS, LINUX], ids=['windows', 'linux'])
def system(request, monkeypatch):
    pin_system(monkeypatch, request.param)


def _hits(text, rel=ENGINE_INI):
    return [(hit.section, hit.key) for hit in zen_guard.scan_ini_text(text, rel)]


@pytest.mark.parametrize('text, hit', [
    ('[Zen.AutoLaunch] // the server\nA=1\n', ('Zen.AutoLaunch', 'A')),
    ('{[Zen.AutoLaunch]}\nA=1\n', ('Zen.AutoLaunch', 'A')),
    ('[Ze{n}.AutoLaunch]\nA=1\n', ('Zen.AutoLaunch', 'A')),
    ('[{Zen}]\nA=1\n', ('Zen', 'A')),
    ('[Zen]\u00a0\nA=1\n', ('Zen', 'A')),
    ('[Zen]\n [Other]\nA=1\n', ('Zen', 'A')),                     # an indented line is no section
    (EDITOR + '~LocalDerivedDataCache=(Path="x")\n', ('/Script/UnrealEd.EditorSettings', 'LocalDerivedDataCache')),
    (EDITOR + 'SharedDerived{DataCache}=(Path="x")\n', ('/Script/UnrealEd.EditorSettings', 'SharedDerivedDataCache')),
    ('[DerivedDataBackendGraph]\nLocal="(P\\x61th=x)"\n', ('DerivedDataBackendGraph', 'Local')),
    ('[MyDerivedDataBackendGraph] // x\nLocal=(Path=x)\n', ('MyDerivedDataBackendGraph', 'Local')),
], ids=['comment', 'braces', 'braces-in-name', 'braces-around-name', 'space', 'indented', 'tilde', 'key-braces', 'escape',
        'graph-comment'])
def test_a_guarded_setting_is_found_as_unreal_reads_it(system, text, hit):
    """#771."""
    assert _hits(text) == [hit]


@pytest.mark.parametrize('text, hits', [
    ('[Zen]\n+A=1\n', [('Zen', '+A')]),                                         # both readings: told once
    (' [Zen]\nA=1\n', [('Zen', 'A')]),                                          # not for Unreal, but refused before
    ('[Zen]\nA=1\n[Zen] // x\nB=1\n', [('Zen', 'A'), ('Zen', 'B')]),
])
def test_what_was_refused_stays_refused(system, text, hits):
    """#771: the second reading only adds to the first."""
    assert _hits(text) == hits


@pytest.mark.parametrize('text', [
    '[Zenith] // Zen\nA=1\n',
    '; [Zen]\n[Core.Log] // [Zen.AutoLaunch]\nLogZen=Warning\n',
    EDITOR + 'LocalDerivedDataCache=(Path="") // empty\nbOther=True // LocalDerivedDataCache\n',
    EDITOR + '[Other] // x\nLocalDerivedDataCache=(Path="x")\n',
    '[DerivedDataBackendGraph] // x\nMinimumDaysToKeepFile=7 // Path=x\n',
])
def test_what_is_no_setting_of_the_cache_is_accepted(system, text):
    """#771: for Unreal the names stand in comments or in other sections."""
    assert [hit for hit in zen_guard._as_unreal_reads_it(text, ENGINE_INI)] == []


def test_ordinary_files_are_accepted(system):
    """#771: with comments, braces, paths and quoted values."""
    text = ('[/Script/Engine.RendererSettings] // look\nr.Foo="C:\\\\new\\\\table"\nPath=C:\\temp\\new\n{A=1}\n'
            '[/Script/UnrealEd.EditorSettings]\nLocalDerivedDataCache=(Path="")\nA="D3D12 {and} an adapter"\n')
    assert _hits(text) == [] and adapter_marker.check_text(text, ENGINE_INI) == ''


REDIRECTS = 'Config/ConfigRedirects.ini'


@pytest.mark.parametrize('text, hit', [
    ('[SectionNameRemap]\nMine=Zen.AutoLaunch\n', ('SectionNameRemap', 'Mine')),
    ('[sectionnameremap]\nMine="/script/unrealed.editorsettings"\n', ('sectionnameremap', 'Mine')),
    ('[SectionNameRemap] // x\nMine=InstalledDerivedDataBackendGraph\n', ('SectionNameRemap', 'Mine')),
    (EDITOR + 'Mine=LocalDerivedDataCache\n', ('/Script/UnrealEd.EditorSettings', 'Mine')),
    ('[Mine]\nX=Zen.AutoLaunch:ExtraArgs\n', ('Mine', 'X')),
    ('[Mine]\nX=/Script/UnrealEd.EditorSettings:SharedDerivedDataCache\n', ('Mine', 'X')),
])
def test_a_redirect_onto_a_guarded_name_is_refused(tmp_path, system, text, hit):
    """#771: Unreal gives the section or key its new name while it loads the config."""
    assert _hits(text, REDIRECTS) == [hit]
    path = tmp_path / 'Config' / 'configredirects.INI'
    path.parent.mkdir()
    path.write_text(text, encoding='utf-8')
    result = zen_guard.scan_project_config(tmp_path)
    assert (result.ok, result.kind) == (False, 'project') and 'configredirects.INI' in result.message


@pytest.mark.parametrize('rel, text', [
    (REDIRECTS, '[SectionNameRemap]\n/Script/Old.Settings=/Script/New.Settings\nZenith=Zenit\n'),
    (REDIRECTS, '[Staging]\nWhitelistDirectories=AllowedDirectories\nX=Staging:Y\n'),
    (REDIRECTS, EDITOR + 'bOld=bNew\nGone=\n'),
    ('Plugins/P/Config/ConfigRedirects.ini', '[SectionNameRemap]\nMine=Zen\n'),    # Unreal reads the project's only
    (ENGINE_INI, '[SectionNameRemap]\nMine=Zen\n'),
])
def test_other_redirects_are_accepted(system, rel, text):
    """#771."""
    assert _hits(text, rel) == []


@pytest.mark.parametrize('text', [
    '[x]\nk="D3D12\\u0020Adapter"\n',
    '[x]\nk="\\x44\\u0033D12 Adapter"\n',
    '[x]\nk="D3D12 \\101dapter"\n',
    '[x]\nk="D3D12\\tAdapter"\n',
    '[x]\nk=D3D{}12 Adapter\n',
    '[x]\nD3D12 {Ad}apter=1\n',
    '[D3D12 Adap{}ter]\nk=1\n',
    '[x]\nk="\\U000000443D12 Adapter"\n',
    '[x]\nk"="D3D12\\{}40Adapter"\n',                 # the quote in the key turns the quoting round
    '[x]\nk"="D3D12\\u{}0020Adapter"\n',
    '[x]\na"="D3D1\\x{}32 Adapter"\n',
])
def test_the_text_of_the_card_lines_is_found_as_unreal_reads_it(system, text):
    """#771: in a section, a key or a value."""
    assert adapter_marker._MARKER_TEXT.search(text) is None
    assert 'D3D12 Adapter' in adapter_marker.check_text(text, ENGINE_INI)


@pytest.mark.parametrize('text', [
    '[x]\nk=D3D12\\tAdapter\n',                        # Unreal decodes quoted values only
    '[x]\nk=D3D12 // {}Adapter\n',                     # hidden by the comment
    '[x]\nk="D3D12{Adapter"\nj=\\x41\n',
    '[x]\nPath=C:\\1\\D3D12\nName=Adapter\n',
])
def test_words_that_unreal_reads_apart_are_accepted_on_windows(text):
    """#771."""
    assert adapter_marker.check_text(text, ENGINE_INI) == ''


def test_a_file_without_such_names_is_not_parsed(monkeypatch):
    """#771: the second reading is slow, and a project may have large ini files."""
    def parsed(text):
        raise AssertionError('parsed')
    monkeypatch.setattr(ini_text, 'parse', parsed)
    text = '[/Script/Engine.Engine]\nPath=C:\\temp\\new // {x}\nk="a \\"quoted\\" word"\nLogZen=Log\n'
    assert _hits(text) == [] and adapter_marker.check_text(text, ENGINE_INI) == ''


def test_a_long_section_name_costs_no_extra_time(system):
    """#771: it is looked at once, not once for each key; counted, not timed."""
    section, keys = 'x' * ini_text.MAX_SECTION, 2000
    text = f'[{section}]\n' + 'k="\\x41"\n' * keys
    for strings in (adapter_marker._ini_strings, forged_lines.ini_strings):
        assert sum(map(len, strings(text))) < 2 * len(text)
    ini_text.folded.cache_clear()
    zen_guard.scan_ini_text(text, ENGINE_INI)
    asked = ini_text.folded.cache_info()
    assert (asked.misses, asked.hits) == (1, keys - 1)


@pytest.mark.parametrize('platform, kind', [(WINDOWS, 'project'), (LINUX, 'refused')])
@pytest.mark.parametrize('text', ['[{}]\nA=1\n', '{{[{}]}}\nA="\\x41"\n'], ids=['plain', 'as Unreal reads it'])
def test_a_section_name_nobody_checks_is_refused(tmp_path, monkeypatch, platform, kind, text):
    """#771: with the file named; the longest name that is checked passes."""
    pin_system(monkeypatch, platform)
    path = tmp_path / 'Config' / 'DefaultEngine.ini'
    path.parent.mkdir()
    path.write_text(text.format('x' * ini_text.MAX_SECTION), encoding='utf-8')
    assert zen_guard.scan_project_config(tmp_path).ok
    path.write_text(text.format('x' * (ini_text.MAX_SECTION + 1)), encoding='utf-8')
    result = zen_guard.scan_project_config(tmp_path)
    assert (result.kind, result.message) == (
        kind, 'Project config file Config/DefaultEngine.ini has a section name that is too long to check.')


def test_such_a_name_in_the_farm_profile_resets_its_settings(tmp_path, system):
    """#771: that check never raises."""
    (tmp_path / 'trash').mkdir()
    profile = tmp_path / 'ueprofile'
    user_state.ensure_profile(profile)
    path = profile_config.config_layers(profile)[0] / 'X' / 'Engine.ini'
    path.parent.mkdir(parents=True)
    path.write_text(f'[{"x" * 5000}]\nA=1\n', encoding='utf-8')
    result = profile_config.scan_farm_profile_config(profile, tmp_path / 'trash')
    assert (result.ok, result.reset, path.exists()) == (True, 1, False)
    assert result.findings == ['X/Engine.ini: a section name is too long']


def test_more_configuration_than_one_check_reads_is_refused_on_windows_too(tmp_path, monkeypatch):
    """#771: ini and JSON files together, by their size only; a Windows machine decides for the farm."""
    pin_system(monkeypatch, WINDOWS)
    for name in ('Demo.uproject', 'a.ini', 'b.ini'):
        (tmp_path / name).write_text('{}', encoding='utf-8')
    (tmp_path / 'a.uasset').write_bytes(b'x' * 100)
    monkeypatch.setattr(file_tree, 'MAX_FILES', 1)
    monkeypatch.setattr(adapter_marker, 'MAX_TOTAL_BYTES', 6)
    assert zen_guard.scan_project_config(tmp_path).ok
    monkeypatch.setattr(adapter_marker, 'MAX_TOTAL_BYTES', 5)
    result = zen_guard.scan_project_config(tmp_path)
    assert (result.kind, result.message) == ('project', 'This project has too much configuration to check.')
