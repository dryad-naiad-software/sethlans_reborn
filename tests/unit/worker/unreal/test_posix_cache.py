# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Unreal cache folder on a Linux worker (#749, UL-CMD-1, UL-ENG-3)."""
import pytest

from sethlans_worker_agent.unreal_executor import cache_dir, posix_cache, posix_facts
from tests._unreal_system import LINUX, pin_system

from ._posix_fakes import ROOT_DISK, WORKER, FakeFacts, mount_line

HOME = '/home/render'
CACHE = f'{HOME}/.local/share/sethlans/worker/unreal'


@pytest.fixture()
def facts(monkeypatch):
    pin_system(monkeypatch, LINUX)
    made = FakeFacts()
    made.folder(HOME, 0o750, uid=WORKER, gid=WORKER)
    monkeypatch.setattr(posix_facts, 'current', made)
    return made


@pytest.mark.parametrize('path', [
    CACHE, '/srv/ue', '/srv/ue-cache_2.0', '/' + 'a' * 73,
    f'/home/{"u" * 32}/.local/share/sethlans/worker/unreal'])
def test_accepted_texts(facts, path):
    """UL-CMD-1: also the longest path that leaves room for the sockets of the last slot's profile, and the usual
    place for the longest user name Linux makes."""
    cache_dir.check_cache_dir_text(path)


@pytest.mark.parametrize('path, text', [
    ('', 'full path'), ('/', 'below /'), ('srv/ue', 'full path'), ('C:\\ue', 'full path'), ('\\\\nas\\ue', 'full path'),
    ('/srv/my ue', 'full path'), ('/srv/ue,x', 'full path'), ('/srv/"ue', 'full path'), ('/srv/ue;x', 'full path'),
    ('/srv/ue\n', 'full path'), ('/srv/\u00fce', 'full path'), ('/srv\\ue', 'full path'),
    ('/srv//ue', "'//'"), ('//srv/ue', "'//'"), ('/srv/ue/', "'/' at the end"), ('/srv/../ue', "'..' parts"),
    ('/srv/./ue', "'.' or"), ('/srv/..', "'..' parts"),
    ('/' + 'a' * 120, 'longer than 120'), ('/' + 'a' * 74, 'longer than 74'),
])
def test_refused_texts_are_told_and_never_touched(facts, path, text):
    """UL-CMD-1: judged as written, not tidied first."""
    with pytest.raises(cache_dir.CacheDirError, match='SETHLANS_UNREAL_CACHE_DIR') as caught:
        cache_dir.resolve_cache_dir(path, env={})
    assert text in str(caught.value) and facts.touched == []


@pytest.mark.parametrize('spoil, text', [
    (lambda f: f.link(f'{HOME}/.local', '/srv'), 'is a link'),
    (lambda f: f.folder(HOME, 0o777, WORKER, WORKER), 'every account may write to /home/render'),
    (lambda f: setattr(f, 'mounts', ROOT_DISK + mount_line(30, 22, HOME, 'nfs4')), 'type nfs4'),
], ids=['link', 'rights', 'mount'])
def test_a_place_that_is_refused(facts, spoil, text):
    """UL-ENG-3."""
    spoil(facts)
    with pytest.raises(cache_dir.CacheDirError) as caught:
        cache_dir.resolve_cache_dir(CACHE, env={})
    assert text in str(caught.value)


def test_missing_folders_above_are_made_one_by_one_for_the_worker_alone_to_write(facts):
    """UL-ENG-3: 0755 at most, and the cache folder itself is left to the owner-only step."""
    posix_cache.make_parents(CACHE)
    parents = ['.local', '.local/share', '.local/share/sethlans', '.local/share/sethlans/worker']
    assert facts.made == [(f'{HOME}/{name}', 0o755) for name in parents]
    posix_cache.make_parents(CACHE)
    assert len(facts.made) == len(parents)


def test_the_folders_above_are_judged_again_before_the_cache_is_made(facts, monkeypatch):
    """UL-ENG-3: a folder that came out writable for others (a default access list) stops it."""
    monkeypatch.setattr(facts, 'mkdir', lambda path, mode: facts.folder(path, 0o777, WORKER, WORKER))
    monkeypatch.setattr(cache_dir.owner_only_acl, 'create_owner_only_dir', lambda path: pytest.fail('made'))
    with pytest.raises(cache_dir.CacheDirError, match='every account may write'):
        cache_dir.prepare_cache_dir(CACHE, env={})


def test_the_rights_of_the_cache_itself_are_repaired_not_refused(facts):
    """UL-ENG-3 is about the folders above; the worker makes its own folder owner-only."""
    facts.folder(CACHE, 0o775, uid=WORKER, gid=100)
    assert posix_cache.check_place(CACHE) is True
