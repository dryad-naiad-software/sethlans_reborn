# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UL-ZEN-2: what must hold for the slot's Zen before Unreal starts on Linux."""
import errno
import os
import struct

import psutil
import pytest

from sethlans_worker_agent.unreal_executor import capabilities, prelaunch, zen_start, zen_table
from tests._unreal_system import LINUX, MACOS, WINDOWS, pin_system
from tests._unreal_worker_state import enable_unreal, reachable, unreal_runtime_reset  # noqa: F401

CACHE, PORT, TABLE = '/farm/uecache', 8668, '/dev/shm/UnrealEngineZen'
OTHER_PORT = 8558


def _entry(pid, wanted=PORT, in_use=PORT):
    return struct.pack('<IHH44xH10x', pid, wanted, 0, in_use)


def _raise(exc):
    def raiser(*_args):
        raise exc
    return raiser


@pytest.mark.parametrize('table, reason', [
    pytest.param(_entry(77), zen_table.OLD_ENTRY, id='live-pid-of-another-program'),
    pytest.param(_entry(77, in_use=OTHER_PORT), zen_table.OLD_ENTRY, id='asked-for-our-port'),
    pytest.param(_entry(77, wanted=OTHER_PORT), zen_table.OLD_ENTRY, id='uses-our-port'),
    pytest.param(_entry(5) + bytes(64) + _entry(77), zen_table.OLD_ENTRY, id='third-entry'),
    pytest.param(_entry(5), '', id='dead-pid'),
    pytest.param(_entry(77, OTHER_PORT, OTHER_PORT), '', id='the-users-own-zen'),
    pytest.param(_entry(77)[:60], '', id='cut-entry'),
    pytest.param(b'', '', id='empty'),
])
def test_an_entry_with_our_port_and_a_live_process_stops_the_start(table, reason):
    """UL-ZEN-2: Unreal would end that PID, whatever it is."""
    assert zen_table.problem(TABLE, PORT, read=lambda path: table, live=lambda pid: pid == 77) == reason


@pytest.mark.parametrize('error, reason', [
    (FileNotFoundError(), ''), (PermissionError(), zen_table.FOREIGN),
    (OSError(errno.ELOOP, 'a link'), zen_table.UNREADABLE),
])
def test_a_table_that_cannot_be_read_stops_the_start_and_a_missing_one_does_not(error, reason):
    """UL-ZEN-2: each cause has its own text."""
    assert zen_table.problem(TABLE, PORT, read=_raise(error)) == reason


@pytest.mark.parametrize('pid, error, state, live', [
    pytest.param(77, None, b'S', True, id='running'),
    pytest.param(77, None, b'Z', False, id='zombie'),
    pytest.param(77, None, None, True, id='state-unreadable'),
    pytest.param(77, errno.EPERM, b'S', True, id='may-not-be-signalled'),
    pytest.param(77, errno.ESRCH, None, False, id='gone'),
    pytest.param(2 ** 32 - 1, errno.ESRCH, None, True, id='no-pid-at-all'),
])
def test_live_means_what_it_means_to_unreal(tmp_path, pid, error, state, live):
    """UL-ZEN-2: every doubt is live."""
    if state is not None:
        (tmp_path / str(pid)).mkdir()
        (tmp_path / str(pid) / 'stat').write_bytes(b'77 (a) Z b) ' + state + b' 1 77')
    signal_zero = _raise(OSError(error, '')) if error else lambda pid, number: None
    assert zen_table.is_live(pid, signal_zero, tmp_path) is live


@pytest.mark.skipif(os.name == 'posix', reason='signal 0 is Ctrl+C on Windows only')
def test_no_signal_is_ever_sent_on_windows():
    """UL-ZEN-2."""
    with pytest.raises(RuntimeError):
        zen_table.is_live(77)


@pytest.mark.parametrize('error, reason', [
    (None, ''), (FileNotFoundError(), ''), (BlockingIOError(), zen_start.LOCK_HELD),
    (PermissionError(), zen_start.LOCK_UNREADABLE),
])
def test_a_held_lock_stops_the_start(error, reason):
    """UL-ZEN-2: held by a healthy server too; a free lock file is no obstacle."""
    paths = []

    def try_lock(path):
        paths.append(path.replace('\\', '/'))
        if error is not None:
            raise error
    assert zen_start.lock_problem(CACHE, 2, try_lock) == reason
    assert paths == ['/farm/uecache/zen-s2/data/.lock']


class Zen:
    def __init__(self, pid, slot, ends_on=('terminate',)):
        self.pid, self.slot, self._ends_on, self.calls = pid, slot, ends_on, []

    def _signal(self, name):
        self.calls.append(name)

    def terminate(self):
        self._signal('terminate')

    def kill(self):
        self._signal('kill')
        raise psutil.NoSuchProcess(self.pid)  # its PID is another process's now

    @property
    def there(self):
        return not set(self.calls) & set(self._ends_on)


@pytest.mark.parametrize('ends_on, calls, left', [
    (('terminate',), ['terminate'], False), (('kill',), ['terminate', 'kill'], False), ((), ['terminate', 'kill'], True),
])
def test_only_the_slots_own_zen_is_stopped(monkeypatch, ends_on, calls, left):
    """UL-ZEN-2: politely first; another slot's and the user's own Zen are never signalled."""
    ours, sibling, users = Zen(1, 2, ends_on), Zen(2, 1), Zen(3, None)
    monkeypatch.setattr(zen_start.zen_private, 'is_farm_zenserver', lambda proc, cache, slot: proc.slot == slot)
    waits = []

    def wait(procs, seconds):
        waits.append(seconds)
        return [proc for proc in procs if proc.there]
    assert zen_start.stop_slot_zen(CACHE, 2, lambda: [ours, sibling, users], wait) == ([ours] if left else [])
    assert ours.calls == calls and sibling.calls == users.calls == [] and sum(waits) <= 25


def test_unreal_is_not_offered_until_the_check_passes_again(monkeypatch):
    """UL-ZEN-2: the cause is looked at again, not at every question."""
    found, now, looks = ['held'], [0.0], []
    monkeypatch.setattr(zen_start, '_files_problem', lambda slot: looks.append(slot.slot) or found[0])
    assert zen_start.before_start(CACHE, PORT, 1, TABLE, stop=lambda *a: [], clock=lambda: now[0]) == 'held'
    assert zen_start.hold_reason(lambda: now[0]) == 'held' and looks == [1]
    now[0], found[0] = 10.0, ''
    assert zen_start.hold_reason(lambda: now[0]) == '' and looks == [1, 1]


def test_the_worker_says_why_it_offers_no_unreal(monkeypatch, unreal_runtime_reset):  # noqa: F811
    """UL-ZEN-2: on the heartbeat and for the poll, from the refused start until the state is gone."""
    enable_unreal(monkeypatch, share_state=reachable())
    assert capabilities.snapshot()['enabled'] is True
    zen_start.before_start(CACHE, PORT, 1, TABLE, stop=lambda *a: ['left'])
    report = capabilities.snapshot()
    assert (report['enabled'], report['disabled_reason']) == (False, zen_start.LOCK_HELD)
    assert capabilities.poll_params(can_take=True) == {}
    monkeypatch.setattr(zen_start, '_files_problem', lambda slot: '')
    zen_start.before_start(CACHE, PORT, 1, TABLE, stop=lambda *a: [])
    assert capabilities.snapshot()['enabled'] is True


@pytest.mark.parametrize('system, table', [(LINUX, TABLE), (WINDOWS, None), (MACOS, None)])
def test_the_server_table_is_the_systems(monkeypatch, system, table):
    """UL-ZEN-2: none where Unreal cannot render."""
    pin_system(monkeypatch, system)
    assert zen_start.server_table() == table


def test_a_zen_that_does_not_end_stops_the_start(monkeypatch):
    """UL-ZEN-2: also when its files look free."""
    monkeypatch.setattr(zen_start, '_files_problem', lambda slot: '')
    assert zen_start.before_start(CACHE, PORT, 0, TABLE, stop=lambda *a: ['left']) == zen_start.LOCK_HELD
    assert zen_start.before_start(CACHE, PORT, 0, TABLE, stop=lambda *a: []) == zen_start.hold_reason() == ''


def test_nothing_applies_where_unreal_has_no_such_table():
    """UL-ZEN-2: Windows starts as before."""
    assert zen_start.before_start(CACHE, PORT, 0, None, stop=_raise(AssertionError)) == ''


def test_a_refused_start_gives_the_job_back(tmp_path):
    """UL-ZEN-2: a local conflict even before the first launch, and the port is not looked at."""
    (tmp_path / 'trash').mkdir()
    result = prelaunch.check_before_launch(
        tmp_path, PORT, [], False, config_check=lambda *a: prelaunch.user_state.ProfileConfigResult(),
        port_check=_raise(AssertionError), zen_check=lambda *a, **k: zen_start.LOCK_HELD)
    assert (result.ok, result.release_reason, result.message) == (False, 'local_conflict', zen_start.LOCK_HELD)
