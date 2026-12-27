# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Start-up scripts of the editor in the farm profile of a Windows worker (#769).

Unreal runs ``init_unreal.py`` from Documents/UnrealEngine/Python at every start, so one job must not leave a script
there for the next. The rules run on every system; what only NTFS and Windows do is tested on Windows."""
import os
import stat
import sys

import pytest

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import launch_env, prelaunch, profile_leftovers, system_table, user_state
from tests._unreal_system import WINDOWS, pin_system

DOCUMENTS = ('Profile', 'Documents')
on_windows = pytest.mark.skipif(sys.platform != 'win32', reason='Windows links and file rules')


@pytest.fixture()
def cache(tmp_path, monkeypatch):
    """A cache folder with its farm profile, and a user's own profile beside it."""
    pin_system(monkeypatch, WINDOWS)
    (tmp_path / 'trash').mkdir()
    user_state.ensure_profile(tmp_path / 'ueprofile')
    _script(tmp_path / 'user' / 'Documents')
    return tmp_path


def _script(documents, folder='Python'):
    path = documents / 'UnrealEngine' / folder / 'init_unreal.py'
    path.parent.mkdir(parents=True)
    path.write_text('x')
    return path


def _remove(cache):
    return profile_leftovers.remove(cache / 'ueprofile', cache / 'trash')


def _users_own_is_there(cache):
    return (cache / 'user' / 'Documents' / 'UnrealEngine' / 'Python' / 'init_unreal.py').read_text() == 'x'


def _junction(path, target):
    import _winapi
    _winapi.CreateJunction(str(target), str(path))


@pytest.mark.parametrize('folder', ['Python', 'python'])
def test_a_script_of_an_earlier_job_is_gone_before_the_next_start(cache, folder):
    """#769: through the check every start runs, in any spelling; the rest of Documents and the user's own stay."""
    documents = (cache / 'ueprofile').joinpath(*DOCUMENTS)
    script, other = _script(documents, folder), documents / 'UnrealEngine' / 'Other' / 'x.txt'
    other.parent.mkdir()
    other.write_text('x')
    seen = prelaunch.check_before_launch(
        cache, 8668, (), first_launch=False, zen_check=lambda *args, **kwargs: '',
        port_check=lambda *args, **kwargs: type('Ports', (), {'ok': True}))
    assert seen.ok and not script.parent.exists() and other.exists() and os.listdir(cache / 'trash') == []
    assert _users_own_is_there(cache)


def test_the_users_python_and_pip_folders_are_cleared_too(cache):
    """#769: Unreal starts Python and pip to install what a plugin needs, and both read them."""
    home = cache / 'ueprofile' / 'Profile'
    left = ['AppData/Roaming/Python/Python311/site-packages/x.pth', 'AppData/Roaming/pip/pip.ini', 'pip/pip.ini']
    kept = home / 'AppData/Roaming/Other/x'
    for path in [*(home / name for name in left), kept]:
        path.parent.mkdir(parents=True)
        path.write_text('x')
    assert _remove(cache) == '' and kept.exists()
    assert os.listdir(home / 'AppData/Roaming') == ['Other'] and not (home / 'pip').exists()


def test_the_folder_is_the_one_the_farms_documents_are_checked_to_be(cache):
    """#769: below the profile, and the same Documents folder that the start-up check compares Unreal's with."""
    record = system_table.current()
    documents = dict((name, parts) for name, parts, _label in record.known_folders)['documents']
    assert record.left_behind[0] == documents + ('UnrealEngine', 'Python') and documents == DOCUMENTS
    assert {parts[0] for parts in record.left_behind} == {'Profile'}
    profile = r'D:\uecache\ueprofile'
    assert user_state.expected_known_folders(profile)['documents'] == launch_env.isolation_env(profile)[
        'USERPROFILE'] + r'\Documents'


def test_a_profile_that_is_a_link_is_refused_not_followed(cache):
    """#769: whatever it leads to is not the farm's."""
    target = cache / 'user'
    target.joinpath(*DOCUMENTS).mkdir(parents=True)
    script = _script(target.joinpath(*DOCUMENTS))
    link = cache / 'ueprofile-s1'
    if sys.platform == 'win32':
        _junction(link, target)
    else:
        link.symlink_to(target, target_is_directory=True)
    assert profile_leftovers.remove(link, cache / 'trash').endswith('is a link') and script.exists()


@on_windows
@pytest.mark.parametrize('parts', [('Profile',), DOCUMENTS, DOCUMENTS + ('UnrealEngine',),
                                   DOCUMENTS + ('UnrealEngine', 'Python')], ids='/'.join)
def test_a_junction_is_moved_as_a_link(cache, parts):
    """#769: at every place on the way; what it leads to keeps every file."""
    path = (cache / 'ueprofile').joinpath(*parts)
    target = cache / 'user'
    for part in parts[1:]:
        target = target / part
    if fs_safe.lexists(path):
        fs_safe.remove_tree(path)
    path.parent.mkdir(exist_ok=True)
    _junction(path, target)
    assert _remove(cache) == '' and not fs_safe.lexists(path) and _users_own_is_there(cache)
    assert os.listdir(cache / 'trash') == []


@on_windows
@pytest.mark.parametrize('folder_too', [False, True])
def test_read_only_scripts_are_gone_too(cache, folder_too):
    """#769: a read-only folder is out of the way in the trash, even where it cannot be deleted at once."""
    script = _script((cache / 'ueprofile').joinpath(*DOCUMENTS))
    os.chmod(script, stat.S_IREAD)
    if folder_too:
        os.chmod(script.parent, stat.S_IREAD)
    assert _remove(cache) == '' and not script.parent.exists() and not list((cache / 'trash').rglob('*.py'))
    for left in (cache / 'trash').iterdir():
        os.chmod(left, stat.S_IWRITE)   # for the clean-up of the test


@on_windows
def test_a_script_still_in_use_stops_the_start_until_it_is_free(cache):
    """#769: a script that cannot be taken away must not run."""
    script = _script((cache / 'ueprofile').joinpath(*DOCUMENTS))
    with open(script, 'rb'):
        assert 'could not move' in _remove(cache)
    assert _remove(cache) == '' and not script.parent.exists()
