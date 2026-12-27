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

from sethlans_worker_agent.unreal_executor import adapter_marker, ini_text, zen_guard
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
