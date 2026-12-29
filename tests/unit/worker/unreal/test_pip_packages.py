# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
#799: the Python packages Unreal installs into a project's ``Intermediate/PipInstall`` do not stop its render.

The links are real ones where the system allows it: a folder link is a junction on Windows (no right needed), a
file link needs a right there, so without it ``bin/python3`` is left out and the rest is still checked.
"""
import os

import pytest

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import pip_packages, zen_guard

BAD_INI = b'[Zen.AutoLaunch]\nDataPath=x\n'
NO_TEXT = b'\xff\xfa no text'


def _folder_link(link, target):
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _file(path, data=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


@pytest.fixture
def engine_python(tmp_path):
    return _file(tmp_path / 'engine' / 'bin' / 'python3', b'the engine')


@pytest.fixture
def project(tmp_path):
    root = tmp_path / 'w' / 'k-s0' / 'Demo'
    _file(root / 'Demo.uproject', b'{}')
    _file(root / 'Config' / 'DefaultEngine.ini', b'[A]\nb=1\n')
    return root


def _environment(folder, engine_python):
    """What ``python -m venv`` and pip leave on 64-bit Linux, with ini files the scan would refuse elsewhere."""
    packages = folder / 'lib' / 'python3.11' / 'site-packages'
    _file(packages / 'one' / 'odd.ini', NO_TEXT)
    _file(packages / 'one' / 'zen.ini', BAD_INI)
    _file(packages / 'one' / 'data.json', b'{')
    _folder_link(folder / 'lib64', folder / 'lib')
    _folder_link(folder / 'elsewhere', engine_python.parent)
    (folder / 'bin').mkdir()
    try:
        os.symlink(engine_python, folder / 'bin' / 'python3')
    except OSError:
        if os.name != 'nt':   # Windows needs a right to make file links
            raise
    return packages


def test_the_environment_unreal_makes_is_left_out_799(project, engine_python):
    _environment(project / 'Intermediate' / 'PipInstall', engine_python)
    result = zen_guard.scan_project_config(project)
    assert result.ok, result.message
    assert result.files == ('Config/DefaultEngine.ini',)


@pytest.mark.parametrize('place', ['Intermediate/lib64', 'Intermediate/PipInstall', 'Content/lib64',
                                   'Plugins/P/Intermediate/PipInstall/lib64', 'Intermediate/PipInstall2/lib64'])
def test_a_link_anywhere_else_is_still_refused_799(project, engine_python, place):
    """Also when the folder itself is the link, and in a folder of that name deeper down."""
    link = project.joinpath(*place.split('/'))
    link.parent.mkdir(parents=True, exist_ok=True)
    _folder_link(link, engine_python.parent)
    result = zen_guard.scan_project_config(project)
    assert f'reparse point at {place})' in result.message


@pytest.mark.parametrize('place', ['Config/x.ini', 'Intermediate/x.ini', 'Saved/Config/LinuxEditor/Engine.ini',
                                   'Plugins/P/Intermediate/PipInstall/x.ini'])
def test_a_bad_ini_elsewhere_is_still_found_799(project, engine_python, place):
    _environment(project / 'Intermediate' / 'PipInstall', engine_python)
    _file(project.joinpath(*place.split('/')), BAD_INI)
    assert [hit.relpath for hit in zen_guard.scan_project_config(project).hits] == [place]


def test_a_folder_with_a_plugin_in_it_is_checked_like_the_rest_799(project):
    """``AdditionalPluginDirectories`` can name it, and then Unreal reads the plugin's config there."""
    plugin = project / 'Intermediate' / 'PipInstall' / 'deep' / 'P'
    _file(plugin / 'P.UPLUGIN', b'{}')
    ini = _file(plugin / 'Config' / 'DefaultP.ini', BAD_INI)
    hits = zen_guard.scan_project_config(project).hits
    assert [hit.relpath for hit in hits] == [ini.relative_to(project).as_posix()]


def test_a_plugin_beside_the_links_brings_the_refusal_back_799(project, engine_python):
    """On purpose: a folder that is checked like the rest may hold no link either."""
    folder = project / 'Intermediate' / 'PipInstall'
    _file(folder / 'P' / 'P.uplugin', b'{}')
    _file(folder / 'lib' / 'a.py')
    _folder_link(folder / 'lib64', folder / 'lib')
    assert 'reparse point at Intermediate/PipInstall/lib64' in zen_guard.scan_project_config(project).message


def test_every_other_walk_still_refuses_the_links_799(project, engine_python):
    _environment(project / 'Intermediate' / 'PipInstall', engine_python)
    with pytest.raises(fs_safe.ReparsePointError):
        fs_safe.walk_tree(project)
    assert pip_packages.FOLDER in pip_packages.walk_project(project).dirs


def test_deleting_the_work_copy_leaves_the_targets_alone_799(project, engine_python):
    _environment(project / 'Intermediate' / 'PipInstall', engine_python)
    assert fs_safe.remove_tree(project.parent) is True
    assert not project.parent.exists() and engine_python.read_bytes() == b'the engine'
