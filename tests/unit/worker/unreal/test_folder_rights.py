# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Folders the engine and the cache may lie in on a POSIX worker (#749, UL-ENG-3)."""
import pytest

from sethlans_worker_agent.unreal_executor import folder_rights

from ._posix_fakes import ROOT_DISK, STRANGER, WORKER, FakeFacts, mount_line

PATH = '/home/render/ue'


@pytest.fixture()
def facts():
    made = FakeFacts()
    made.folder('/home/render', 0o750, uid=WORKER, gid=WORKER)
    made.folder(PATH, 0o700, uid=WORKER, gid=WORKER)
    return made


def refusal(facts, path=PATH, **kwargs):
    with pytest.raises(folder_rights.RightsError) as caught:
        folder_rights.check_way(path, facts, **kwargs)
    return str(caught.value)


def test_a_private_folder_is_fine(facts):
    """UL-ENG-3."""
    assert folder_rights.check_way(PATH, facts) == (PATH, True)


@pytest.mark.parametrize('mode, uid, gid, text', [
    (0o777, WORKER, WORKER, 'every account may write to /home/render'),
    (0o775, WORKER, 100, 'a group may write to /home/render'),
    (0o755, STRANGER, STRANGER, 'another account owns /home/render'),
    (0o1777, STRANGER, STRANGER, 'another account owns /home/render'),
])
def test_a_folder_above_that_others_can_change_is_refused(facts, mode, uid, gid, text):
    """UL-ENG-3: whoever may write there can swap everything below."""
    facts.folder('/home/render', mode, uid, gid)
    assert text in refusal(facts)


@pytest.mark.parametrize('mode, uid, gid', [(0o1777, 0, 0), (0o1775, WORKER, 100), (0o775, WORKER, WORKER)],
                         ids=['sticky', 'sticky-group', 'own-group'])
def test_accepted_shared_folders(facts, mode, uid, gid):
    """UL-ENG-3: sticky folders, and the worker's own group while nobody else is in it."""
    facts.folder('/home/render', mode, uid, gid)
    assert folder_rights.check_way(PATH, facts)[1]


@pytest.mark.parametrize('members', [{WORKER, STRANGER}, {WORKER, -1}, set()],
                         ids=['second-member', 'unknown-name', 'a-directory-that-does-not-tell'])
def test_the_own_group_counts_only_with_the_worker_as_its_one_known_member(facts, members):
    """UL-ENG-3."""
    facts.folder('/home/render', 0o775, WORKER, WORKER)
    facts.members[WORKER] = members
    assert 'a group may write' in refusal(facts)


def test_the_own_group_does_not_count_on_a_folder_with_an_access_list(facts):
    """UL-ENG-3: the group's bits then stand for the rights of everyone in the list."""
    facts.folder('/home/render', 0o775, WORKER, WORKER)
    facts.access_lists.add('/home/render')
    assert 'a group may write to /home/render' in refusal(facts)
    facts.folder('/home/render', 0o755, WORKER, WORKER)  # the bits say nobody in the list may write
    assert folder_rights.check_way(PATH, facts)[1]


@pytest.mark.parametrize('strict_from, refused', [('/home/render', True), (PATH, False), ('/home/ren', False)])
def test_the_sticky_bit_excuses_only_folders_above_the_strict_one(facts, strict_from, refused):
    """UL-ENG-3: anyone may still add a file to a sticky folder."""
    facts.folder('/home/render', 0o1777)
    if refused:
        assert 'every account may write to /home/render' in refusal(facts, strict_from=strict_from)
    else:
        assert folder_rights.check_way(PATH, facts, strict_from=strict_from)[1]


def test_a_folder_with_too_many_files_is_refused_without_looking_at_them(facts, monkeypatch):
    """UL-ENG-3: the check has an end."""
    monkeypatch.setattr(folder_rights, 'MAX_FILES', 2)
    for name in 'abc':
        facts.file(f'{PATH}/{name}')
    with pytest.raises(folder_rights.RightsError, match='too many to check'):
        folder_rights.check_files(PATH, facts)
    assert facts.touched == []


@pytest.mark.parametrize('fs_type', ['nfs4', 'cifs', 'autofs', 'fuse.sshfs', 'fuseblk', 'somethingnew'])
def test_a_mount_that_is_not_known_as_local_is_refused_before_it_is_touched(facts, fs_type):
    """UL-ENG-3: a dead network mount never answers, so the table is asked first."""
    facts.mounts = ROOT_DISK + mount_line(30, 22, '/home/render', fs_type)
    assert fs_type in refusal(facts)
    assert facts.touched == ['/', '/home']


def test_memory_and_image_file_systems_may_lead_to_a_local_disk_but_not_hold_it(facts):
    """UL-ENG-3."""
    facts.mounts = mount_line(22, 1, '/', 'overlay')
    assert 'overlay' in refusal(facts)
    facts.mounts += mount_line(30, 22, '/home', 'ext4')
    assert folder_rights.check_way(PATH, facts)[1]


def test_a_missing_folder_is_judged_by_where_it_would_be_made(facts):
    """UL-ENG-3."""
    assert folder_rights.check_way(PATH + '/new/cache', facts) == (PATH + '/new/cache', False)
    facts.mounts = ROOT_DISK + mount_line(30, 22, PATH, 'tmpfs')
    assert 'tmpfs' in refusal(facts, PATH + '/new/cache')


@pytest.mark.parametrize('target, resolved', [
    ('/home/render/ue', PATH), ('render/ue', PATH), ('../home/render/ue', PATH), ('/home/render/two', PATH)])
def test_links_are_followed_step_by_step(facts, target, resolved):
    """UL-ENG-3: the real folder comes back, and every folder on the way was checked."""
    facts.link('/home/engine', target)
    facts.link('/home/render/two', 'ue', uid=WORKER)
    assert folder_rights.check_way('/home/engine', facts) == (resolved, True)
    facts.folder('/home/render', 0o777, WORKER, WORKER)
    assert 'every account may write' in refusal(facts, '/home/engine')


def test_links_refused_foreign_circular_or_to_a_network_mount(facts):
    """UL-ENG-3."""
    facts.link('/home/engine', PATH)
    with pytest.raises(folder_rights.LinkError):
        folder_rights.check_way('/home/engine', facts, follow_links=False)
    facts.link('/home/engine', PATH, uid=STRANGER)
    assert 'another account owns /home/engine' in refusal(facts, '/home/engine')
    facts.link('/home/engine', '/home/engine')
    assert 'too many links' in refusal(facts, '/home/engine')
    facts.mounts = ROOT_DISK + mount_line(30, 22, '/net', 'nfs4')
    facts.link('/home/engine', '/net/ue')
    facts.touched.clear()
    assert 'nfs4' in refusal(facts, '/home/engine')
    assert not [path for path in facts.touched if path.startswith('/net')]
