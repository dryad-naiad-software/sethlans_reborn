# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hostile project costs little time and memory, and its texts stay short and clean (#755).

The large inputs are ones for which the work once grew with the square of their size: minutes, not a moment."""
import os

import pytest

from sethlans_worker_agent.unreal_executor.windows_values import check, file_tree, ini_layers, wording
from sethlans_worker_agent.unreal_executor.windows_values.file_tree import TOO_MUCH, FileTree
from shared.unreal.shots_result import clean_text

from ._projects import ENGINE_ONLY

WIN_ENGINE = 'Config/Windows/WindowsEngine.ini'


def test_a_number_of_endless_digits(world):
    """UL-PIC-7: the value is compared as text and refused as one that cannot be passed."""
    refusal, = world.check(f"AudioSampleRate={'1' * 1_000_000}x\n").refusals
    assert refusal.startswith("This project's Windows setting AudioSampleRate (Config/DefaultEngine.ini) has a value")


@pytest.mark.parametrize('command, kept', [('+', 40_000), ('-', 0)], ids=['added', 'and removed again'])
def test_one_key_with_very_many_values(world, command, kept):
    """UL-PIC-7: a line costs the same, however many values its key has already."""
    names = [f'k={number}\n' for number in range(40_000)]
    world.project({'Config/DefaultEngine.ini': '[S]\n+' + '+'.join(names) + (command + command.join(names))})
    files = ini_layers.ConfigFiles(FileTree(world.engine_root / 'Engine', trusted=True), FileTree(world.folder))
    assert len(files.branch(check.WINDOWS, 'Engine').values('S', 'K')) == kept


def test_one_windows_only_key_on_very_many_lines(world):
    """UL-PIC-8: a key is compared once, not once a line."""
    world.project({WIN_ENGINE: '[SystemSettings]\n' + ''.join(f'+r.X={number}\n' for number in range(20_000))})
    refusal, = world.check().refusals
    assert refusal.startswith(f"This project sets r.X for Windows only ({WIN_ENGINE}).")


def _count_listings(monkeypatch):
    seen, real = [], os.listdir

    def listdir(path):
        seen.append(str(path))
        return real(path)
    monkeypatch.setattr(file_tree.os, 'listdir', listdir)
    return seen


def test_plugin_folders_named_again_and_again(world, monkeypatch):
    """UL-PIC-5: repeated, nested and other-case entries walk no folder twice, and a plugin is still found."""
    world.project({f'Extra/a/b{number}/c/X{number}.uplugin': {} for number in range(5)})
    entries = ['Extra', 'extra', 'Extra/a', 'EXTRA/A', 'Extra/a/b1', '/Extra/', 'Extra\\a'] * 20_000
    world.project({'P.uproject': {'AdditionalPluginDirectories': entries, 'Plugins': []}})
    listed = _count_listings(monkeypatch)
    found = check.plugin_check.check(FileTree(world.engine_root / 'Engine', trusted=True), FileTree(world.folder),
                                     'P.uproject', check.LINUX)
    assert found.plugins == tuple(f'Extra/a/b{number}/c' for number in range(5))
    assert len(listed) == len(set(listed))


def test_too_many_different_plugin_folders(world):
    """UL-PIC-5."""
    world.project({'P.uproject': {'AdditionalPluginDirectories': [f'F{number}' for number in range(101)]}})
    assert world.check().refusals == (TOO_MUCH,)


@pytest.mark.parametrize('module, limit, value', [(file_tree, 'MAX_TOTAL_BYTES', 3000), (file_tree, 'MAX_FILES', 9),
                                                  (ini_layers, 'MAX_LINES', 25)])
def test_a_project_has_one_budget_over_all_its_files(world, monkeypatch, module, limit, value):
    """UL-PIC-8: many small files are refused like one that is too large; the engine's own files do not count."""
    assert world.check().refusals == ()
    monkeypatch.setattr(module, limit, value)
    assert world.check().refusals == ()
    world.project({f'Plugins/X{number}/X{number}.uplugin': {} for number in range(10)})
    world.project({f'Plugins/X{number}/Config/Engine.ini': f"[S]\nk{number}={'v' * 300}\nm=1\nn=2\n"
                   for number in range(10)})
    assert world.check().refusals == (TOO_MUCH,)


def test_a_section_name_nobody_checks(world):
    """#771: the project's is refused, the engine's is this computer's fault; the longest one checked passes."""
    assert world.check(f"[{'x' * 4096}]\nk=1\n").refusals == ()
    assert world.check(f"[{'x' * 4097}]\nk=1\n").refusals == (TOO_MUCH,)
    world.engine({'Config/BaseEngine.ini': f"[{'x' * 4097}]\nk=1\n"})
    with pytest.raises(OSError, match=r"^Unreal Engine file Config/BaseEngine.ini has a section name that is too long\.$"):
        world.check()


def test_a_large_folder_is_not_searched_name_by_name(tmp_path, monkeypatch):
    """UL-PIC-8: another spelling is looked up, and the first of two names that differ only in case counts."""
    names = [f'File{number}.ini' for number in range(20_000)] + ['same.ini', 'SAME.ini']
    monkeypatch.setattr(file_tree.os, 'listdir', lambda path: names)
    monkeypatch.setattr(FileTree, '_mode', lambda self, rel: 0)
    tree = FileTree(tmp_path)
    assert [tree.find(f'fILE{number}.ini') for number in range(20_000)] == names[:20_000]
    assert (tree.find('same.ini'), tree.find('Same.ini'), tree.find('none.ini')) == ('same.ini', 'SAME.ini', None)


def test_a_file_that_cannot_be_read_is_not_the_projects_fault(world, monkeypatch):
    """UL-PIC-8: an ``OSError`` for this computer, naming the file but no folder of this computer."""
    real = os.open

    def failing(path, *args, **more):
        if str(path).endswith('DefaultEngine.ini'):
            raise PermissionError(13, 'Permission denied', str(path))
        return real(path, *args, **more)
    monkeypatch.setattr(file_tree.os, 'open', failing)
    with pytest.raises(OSError) as caught:
        check.check_project(world.engine_root, world.uproject)
    assert str(caught.value) == "Project file Config/DefaultEngine.ini cannot be read (PermissionError)."


@pytest.mark.skipif(not hasattr(os, 'mkfifo'), reason="a named pipe in a folder exists on POSIX only")
def test_a_pipe_is_refused_without_waiting(world, monkeypatch):
    """UL-PIC-8: also when it takes a file's place after the look."""
    path = world.folder / 'Config' / 'DefaultEngine.ini'
    path.unlink()
    os.mkfifo(path)
    refused = ("Project file Config/DefaultEngine.ini is not a regular file.",)
    assert world.check().refusals == refused
    real = FileTree._mode
    monkeypatch.setattr(FileTree, '_mode', lambda self, rel: 0o100644 if rel.endswith('Engine.ini') else real(self, rel))
    assert world.check().refusals == refused


def test_texts_of_a_project_are_clean_and_short(world):
    """UL-PIC-5, UL-PIC-8: a name is cut inside its sentence, so the advice stays; no control characters."""
    name = 'A\n\x1b[31m\ud800' + 'n' * 300_000
    world.project({'P.uproject': {'Plugins': [{'Name': name, 'Enabled': True}]}})
    result = world.check('ReverbPlugin=' + 'r' * 5000 + '\n')
    assert len(result.refusals) == 2
    assert result.refusals[0].startswith("This project needs the Unreal plugin A[31mnnn")
    assert result.refusals[0].endswith("n..., which is not in the Unreal Engine of this computer.")
    assert result.refusals[1].endswith("or render it on Windows.")
    for text in (*result.refusals, *result.sound_plugins.values()):
        assert len(text) <= 400 and text == clean_text(text)


def test_only_the_first_sentences_are_kept(world):
    """UL-PIC-8."""
    result = world.check(''.join(f'k{number}=1\n' for number in range(10_000))
                         + '[SystemSettings]\n' + ''.join(f'r.A{number}=1\n' for number in range(50)))
    assert len(result.warnings) == wording.MAX_SENTENCES + 1
    assert result.warnings[-1] == "... and 9980 more."
    assert {key: value for _section, key, value in result.entries} == ENGINE_ONLY


def test_plugins_and_settings_of_an_ordinary_project_fit(world):
    """The limits leave ordinary projects alone."""
    world.project({f'Plugins/X{number}/X{number}.uplugin': {} for number in range(40)})
    world.project({f'Plugins/X{number}/Config/Engine.ini': '[S]\nk=1\n' for number in range(40)})
    assert world.check('[SystemSettings]\n' + 'r.X=1\n' * 1000).refusals == ()
