# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
With the share behind a local folder, the job thread never touches it, so a
dead mount cannot hold up a cancel (#750: UL-SH-6). The reading itself is a
fake here; ``test_share_local_folder`` uses real files.
"""
import contextlib
import io
import threading
import types

import pytest

from sethlans_worker_agent import share_files, share_folder, share_posix
from sethlans_worker_agent.project_archive import overlay, share_copy
from sethlans_worker_agent.project_archive.abort import Abort
from sethlans_worker_agent.project_archive.errors import AbortedError
from sethlans_worker_agent.project_archive.reachability import Reachability
from shared.unreal.unc import validate_unc_dir, validate_unc_path

ROOT = validate_unc_dir(r'\\nas.lan\sethlans')
PATH = share_files.SharePath(ROOT, validate_unc_path(r'\\nas.lan\sethlans\incoming\Demo.zip'))
FOLDER = share_files.SharePath(ROOT, validate_unc_path(r'\\nas.lan\sethlans\fixes'))


class Share:
    """Stands in for ``share_posix``: notes the thread of every touch; ``blocked`` makes the mount dead."""

    def __init__(self, source):
        self.source, self.threads = source, set()
        self.answers, self.entered, self.closed = threading.Event(), threading.Event(), threading.Event()
        self.answers.set()

    def touch(self):
        self.threads.add(threading.current_thread())
        self.entered.set()
        assert self.answers.wait(5)

    @contextlib.contextmanager
    def open_root(self, root):
        self.touch()
        yield 0, 'real'

    def open_file(self, _root_fd, _parts):
        self.touch()
        share = self

        class Reader(io.FileIO):
            def read(self, size=-1):
                share.touch()
                return super().read(size)

            def close(self):
                if not self.closed:
                    share.touch()
                super().close()
                share.closed.set()
        return Reader(self.source, 'rb')


@pytest.fixture()
def share(tmp_path, monkeypatch):
    source = tmp_path / 'source.zip'
    source.write_bytes(b'archive')
    fake = Share(source)
    monkeypatch.setattr(share_folder, 'native_unc', lambda: False)
    monkeypatch.setattr(share_posix, 'open_root', fake.open_root)
    monkeypatch.setattr(share_posix, 'open_file', fake.open_file)
    monkeypatch.setattr(share_posix, 'find', lambda real, names, last_link=True: str(source))
    monkeypatch.setattr(share_posix, 'parts_below', lambda real, found: ('source.zip',))
    yield fake
    fake.answers.set()


def copy(tmp_path, pin='', abort=None, reserve=None):
    reservation = types.SimpleNamespace(consume=lambda size: None, release=lambda: None)
    return share_copy.copy_archive(PATH, tmp_path, pin, abort or Abort(), max_bytes=1 << 20, stall_seconds=60,
                                   poll_seconds=0.01, reserve=reserve or (lambda size: reservation))


def test_the_whole_copy_runs_on_other_threads(tmp_path, share):
    pin = 'e7e13a9d8f1e0f5b4ed6f3a7f6f3b9d9'  # wrong on purpose: the refusal comes after every read
    with pytest.raises(share_copy.ArchivePinMismatchError):
        copy(tmp_path, pin)
    assert share.closed.is_set() and share.threads
    assert threading.current_thread() not in share.threads


def test_the_probes_run_in_the_probe_pool(share):
    state = types.SimpleNamespace(root=ROOT, reachable=True)
    assert Reachability(5.0, state_fn=lambda: state).check(ROOT, 'incoming/Demo.zip', 'file') is True
    assert share.threads and all(thread.name.startswith('unreal-probe-') for thread in share.threads)


@pytest.mark.parametrize('start', [
    lambda tmp_path, abort: copy(tmp_path, abort=abort),
    lambda tmp_path, abort: overlay.stage_overlay(FOLDER, tmp_path / 'o', '0' * 64, abort, reserve=None,
                                                  poll_seconds=0.01),
], ids=['archive', 'overlay'])
def test_a_cancel_does_not_wait_for_a_dead_mount(tmp_path, share, start):
    share.answers.clear()
    cancel = threading.Event()
    threading.Thread(target=lambda: (share.entered.wait(5), cancel.set()), daemon=True).start()
    with pytest.raises(AbortedError):
        start(tmp_path, Abort(cancel=cancel))
    assert not share.answers.is_set()  # it still does not answer


def test_a_file_opened_after_the_cancel_is_closed_again(tmp_path, share):
    share.answers.clear()
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(AbortedError):
        copy(tmp_path, abort=Abort(cancel=cancel))
    assert share.entered.wait(5)
    share.answers.set()  # the opening ends now, and nobody takes its file
    assert share.closed.wait(5)


def test_a_file_whose_state_cannot_be_read_is_closed(tmp_path, share, monkeypatch):
    def fstat(fd):
        raise OSError(5, 'Input/output error')
    monkeypatch.setattr(share_files.os, 'fstat', fstat)
    with pytest.raises(share_copy.ShareUnavailableError, match='cannot be read: Input/output error: incoming/Demo.zip'):
        share_files.ShareFile(PATH).examine()
    assert share.closed.is_set()


def test_an_opened_file_that_is_not_copied_is_closed_on_another_thread(tmp_path, share):
    def no_room(size):
        raise share_copy.ArchiveError('no room')
    with pytest.raises(share_copy.ArchiveError, match='no room'):
        copy(tmp_path, reserve=no_room)
    assert share.closed.wait(5) and threading.current_thread() not in share.threads
