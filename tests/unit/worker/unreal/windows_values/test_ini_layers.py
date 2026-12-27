# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which files count, in which order, and what a project file may be (#755, UL-PIC-7)."""
import pytest

from sethlans_worker_agent.unreal_executor.windows_values import check, file_tree, systems
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import FileTree
from sethlans_worker_agent.unreal_executor.windows_values.ini_layers import ConfigFiles
from tests.integration.manager.scene_links import folder_link

from ._projects import SM6

LAYERS = [('engine', 'Config/BaseEngine.ini'), ('engine', 'Config/Windows/BaseWindowsEngine.ini'),
          ('project', 'Config/DefaultEngine.ini'), ('project', 'Config/GeneratedEngine.ini'),
          ('engine', 'Config/Windows/WindowsEngine.ini'), ('engine', 'Platforms/Windows/Config/WindowsEngine.ini'),
          ('project', 'Config/Windows/WindowsEngine.ini'), ('project', 'Platforms/Windows/Config/WindowsEngine.ini'),
          ('project', 'Config/Windows/GeneratedWindowsEngine.ini'), ('project', 'Config/UserEngine.ini'),
          ('project', 'Plugins/X/Config/Engine.ini'), ('project', 'Plugins/X/Config/Windows/WindowsEngine.ini')]


def _windows(world, plugins=()):
    files = ConfigFiles(FileTree(world.engine_root / 'Engine', trusted=True), FileTree(world.folder), plugins)
    return files.branch(systems.WINDOWS, 'Engine')


def _texts(branch, section, key):
    return [value.text for value in branch.values(section, key)]


def test_a_later_file_wins_in_unreals_order(world):
    """UL-PIC-7: with every file present the last one decides, and so on down the list."""
    for number, (where, rel) in enumerate(LAYERS):
        getattr(world, where)({rel: f'[S]\nk={number}\n'})
    for number, (where, rel) in reversed(list(enumerate(LAYERS))):
        value = _windows(world, ['Plugins/X']).last('s', 'K')
        assert (value.text, value.source) == (str(number), rel if where == 'project' else '')
        folder = world.folder if where == 'project' else world.engine_root / 'Engine'
        folder.joinpath(*rel.split('/')).unlink()


@pytest.mark.parametrize('lines, expected', [
    ('+k=a\n+k=b', ['a', 'b']),        # a is there already
    ('.k=a', ['a', 'a']),
    ('-k=a\n-k=z', []),
    ('+k=b\n.k=a\n-k=a', ['a', 'b']),  # the newest of two equal values goes
    ('!k=\n+k=c', ['c']),
    ('+k=b\nk=c', ['a', 'c']),         # a plain line replaces the last one
    ('@k=Name', ['a']),
])
def test_array_commands(world, lines, expected):
    """UL-PIC-7: ``+ - . !`` across two files."""
    world.engine({'Config/BaseEngine.ini': '[S]\n+k=a\n'})
    world.project({'Config/DefaultEngine.ini': f'[S]\n{lines}\n'})
    assert _texts(_windows(world), 'S', 'k') == expected


@pytest.mark.parametrize('encode', [
    lambda text: b'\xef\xbb\xbf' + text.encode(), lambda text: b'\xff\xfe' + text.encode('utf-16-le'),
    lambda text: b'\xfe\xff' + text.encode('utf-16-be')], ids=['utf-8 mark', 'utf-16 le', 'utf-16 be'])
def test_marked_files_are_decoded(world, encode):
    """UL-PIC-7: the encodings Unreal writes."""
    world.project({'Config/DefaultEngine.ini': encode(SM6 + 'AudioSampleRate=44100\n')})
    assert world.passed() == {'AudioSampleRate': '44100'}


def test_names_are_found_without_case(world):
    """UL-PIC-7: Unreal on Linux finds a file whose name differs only in case, so the check must too."""
    (world.folder / 'Config' / 'DefaultEngine.ini').unlink()
    world.project({'Config/defaultENGINE.ini': SM6.replace('[/Script', '[/SCRIPT') + 'audiosamplerate=44100\n'})
    assert world.passed() == {'AudioSampleRate': '44100'}


def test_a_link_in_the_project_is_refused_unread(world, tmp_path):
    """UL-PIC-8: a project is untrusted; nothing outside it is read."""
    (world.folder / 'Config').rename(tmp_path / 'outside')
    folder_link(tmp_path / 'outside', world.folder / 'Config')
    assert world.check().refusals == ("Project file Config is a link; projects with links are not rendered.",)


@pytest.mark.parametrize('content, reason', [
    (b'\xff\x00\xfa', "is not a valid UTF-8 or UTF-16 text file."),
    (b'[A]\nk=' + b'v' * 40, "is too large to check."),
])
def test_a_file_that_cannot_be_judged_refuses_the_project(world, monkeypatch, content, reason):
    """UL-PIC-8: never a silent guess. The engine's own files are this computer's fault: an ``OSError``."""
    monkeypatch.setattr(file_tree, 'MAX_FILE_BYTES', 30)
    world.engine({'Config/BaseEngine.ini': '', 'Config/BaseDeviceProfiles.ini': '', 'Config/Linux/LinuxEngine.ini': '',
                  'Config/Windows/BaseWindowsEngine.ini': ''})
    world.project({'Config/DefaultEngine.ini': content})
    assert world.check().refusals == (f"Project file Config/DefaultEngine.ini {reason}",)
    world.engine({'Config/BaseEngine.ini': content})
    with pytest.raises(OSError, match='Unreal Engine file Config/BaseEngine.ini'):
        check.check_project(world.engine_root, world.uproject)
