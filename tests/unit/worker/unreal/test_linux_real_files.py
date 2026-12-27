# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The real Linux answers the engine and cache rules rest on (#749). Nothing here needs or starts Unreal."""
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from sethlans_worker_agent import mount_table
from sethlans_worker_agent.unreal_executor import cache_dir, folder_rights, posix_facts, user_state
from tests._unreal_system import LINUX, pin_system

from ._posix_fakes import ROOT_DISK

pytestmark = pytest.mark.skipif(sys.platform != 'linux', reason='real file rights and mounts of Linux')


class RealButOneDisk(posix_facts.PosixFacts):
    """The real files, but every path is on one local disk: the runner's may be in memory or an image."""

    def mountinfo(self):
        return ROOT_DISK


@pytest.fixture()
def short(monkeypatch):
    """A folder with a path short enough for a cache; the folder above is root's sticky one."""
    st = os.lstat('/tmp')
    if st.st_uid != 0 or not st.st_mode & stat.S_ISVTX or not stat.S_ISDIR(st.st_mode):
        pytest.skip('/tmp is not the usual folder here')
    pin_system(monkeypatch, LINUX)
    monkeypatch.setattr(posix_facts, 'current', RealButOneDisk())
    folder = Path(tempfile.mkdtemp(prefix='ul', dir='/tmp'))
    yield folder
    shutil.rmtree(folder, ignore_errors=True)


def test_the_kernels_own_table_is_understood():
    """UL-ENG-3: the root folder has a mount, and its type is a word."""
    mounts = mount_table.parse(posix_facts.PosixFacts().mountinfo())
    assert mount_table.find(mounts, '/') is not None and mount_table.fs_type(mounts, '/proc/self') == 'proc'


def test_a_new_file_has_no_capability_and_runs_only_with_the_execute_bit(tmp_path):
    """UL-ENG-1: also for root, for whom a file without any execute bit does not run either."""
    program = tmp_path / 'program'
    program.write_bytes(b'#!/bin/sh\n')
    facts = posix_facts.PosixFacts()
    os.chmod(program, 0o644)
    assert facts.has_capability(str(program)) is False and facts.may_execute(str(program)) is False


def test_an_access_list_is_seen(tmp_path):
    """UL-ENG-3: written as ``setfacl`` does (acl(5)): the owner, one named account, the group, a mask, others."""
    facts, nobody = posix_facts.PosixFacts(), 0xFFFFFFFF
    assert facts.has_access_list(str(tmp_path)) is False
    entries = [(0x01, 7, nobody), (0x02, 7, os.geteuid()), (0x04, 5, nobody), (0x10, 7, nobody), (0x20, 5, nobody)]
    value = struct.pack('<I', 2) + b''.join(struct.pack('<HHI', *entry) for entry in entries)
    try:
        os.setxattr(tmp_path, 'system.posix_acl_access', value)
    except OSError as exc:
        pytest.skip(f'no access lists on this file system ({exc})')
    assert facts.has_access_list(str(tmp_path)) is True


def test_the_names_in_a_folder_have_a_limit(tmp_path):
    """UL-ENG-3."""
    for name in 'abc':
        (tmp_path / name).touch()
    facts = posix_facts.PosixFacts()
    assert sorted(facts.names(str(tmp_path), 9)) == ['a', 'b', 'c'] and len(facts.names(str(tmp_path), 2)) == 2


def test_the_worker_is_in_its_own_group():
    """UL-ENG-3: the real user database answers."""
    facts = posix_facts.PosixFacts()
    group = facts.primary_group(facts.euid())
    if group is None:
        pytest.skip('this account is not in the user database')
    assert facts.euid() in facts.group_members(group)


def test_a_cache_is_made_owner_only_below_folders_nobody_else_can_change(short):
    """UL-ENG-3, UL-CMD-1: from nothing to a finished cache, whatever the umask."""
    before = os.umask(0)
    try:
        prepared = cache_dir.prepare_cache_dir(f'{short}/a/ue', env={})
        cache_dir.complete_cache_dir(prepared)
    finally:
        os.umask(before)
    assert prepared.created and prepared.content_trusted
    assert [stat.S_IMODE(os.stat(path).st_mode) for path in (short / 'a', short / 'a/ue')] == [0o755, 0o700]


def test_a_folder_opened_to_others_after_the_start_is_found_again(short):
    """UL-ENG-3: the last check, made while the worker holds the cache."""
    prepared = cache_dir.prepare_cache_dir(f'{short}/a/ue', env={})
    os.chmod(short / 'a', 0o777)
    with pytest.raises(cache_dir.CacheDirError, match='every account may write'):
        cache_dir.complete_cache_dir(prepared)


def test_a_link_above_the_cache_is_refused(short):
    """UL-ENG-3."""
    (short / 'real').mkdir(mode=0o755)
    os.symlink('real', short / 'link')
    with pytest.raises(cache_dir.CacheDirError, match='is a link'):
        cache_dir.prepare_cache_dir(f'{short}/link/ue', env={})
    assert folder_rights.check_way(f'{short}/link')[0] == f'{short}/real'


def test_the_probe_child_resolves_every_folder_into_the_farm_profile(short):
    """UL-ISO-2: with this computer's ``xdg-user-dir``, or without one."""
    if subprocess.run([sys.executable, '-I', '-c', ''], env={}, check=False, stderr=subprocess.DEVNULL).returncode:
        pytest.skip("this Python only starts with library settings that a start of Unreal never gets")
    profile = f'{short}/ueprofile'
    user_state.ensure_profile(profile)
    result = user_state.check_known_folders(profile, run=subprocess.run)
    assert result.ok, result.reason
