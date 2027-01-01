# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The alert for a nearly full manager disk (#932)."""
import logging
import threading
from pathlib import Path

import pytest

from sethlans_manager import disk_reserve
from sethlans_manager.body_limits import GIB
from workers.models import Notification
from workers.services import disk_alert, worker_watch

pytestmark = pytest.mark.django_db
REAL_FOLDERS, REAL_DISK_OF = disk_alert.folders, disk_alert._disk_of

ONE_DISK = {'scenes': 'data/scenes', 'uploads': 'data/upload-tmp', 'pictures': 'data/media', 'database': 'data'}
TWO_DISKS = {**ONE_DISK, 'pictures': 'big/media'}


class Disks:
    """The free GiB of each disk, named by the first part of a folder; ``None`` cannot be read."""

    def __init__(self, monkeypatch):
        self.free = {}
        self._patch = monkeypatch.setattr
        self._patch(disk_alert, '_disk_of', lambda folder: Path(folder).parts[0])
        self._patch(disk_reserve, 'free_bytes', self._free)
        self.use(ONE_DISK)

    def use(self, folders):
        self._patch(disk_alert, 'folders', lambda: folders)

    def _free(self, folder):
        free = self.free[Path(folder).parts[0]]
        return None if free is None else int(free * GIB)

    def tick(self, **free):
        self.free.update(free)
        worker_watch.run_once()
        return list(Notification.objects.filter(
            kind='disk_low', acknowledged_at__isnull=True).values_list('message', flat=True))


@pytest.fixture
def disks(monkeypatch):
    return Disks(monkeypatch)


def test_the_limits_follow_the_reserve_of_the_uploads():
    """#932: an alert below twice the reserve, cleared above three times."""
    assert (disk_reserve.ALERT_BELOW, disk_reserve.ALERT_CLEARED_ABOVE) == (10 * GIB, 15 * GIB)


def test_raised_below_the_first_limit_and_cleared_above_the_second(disks):
    """#932: nothing at 10 GiB, one alert below it that stays up to 15 GiB, and a new one after it was cleared."""
    assert disks.tick(data=10) == []
    assert len(disks.tick(data=9.9)) == len(disks.tick(data=8)) == len(disks.tick(data=15)) == 1
    assert Notification.objects.count() == 1
    assert disks.tick(data=15.1) == []
    assert disks.tick(data=12) == []
    assert len(disks.tick(data=9)) == 1
    assert Notification.objects.count() == 2


def test_the_text_names_what_is_full_the_room_and_the_ways_out(disks):
    """#932: plain words and no path."""
    (message,) = disks.tick(data=8.25)
    assert message == (
        'The disk with the scenes, the arriving uploads, the finished pictures and videos and the database '
        'is nearly full: 8.2 GiB free. Below 5 GiB new scenes are refused. '
        'Delete old renders or projects, or give the disk more space.')
    assert Notification.objects.get().link == '/projects'


@pytest.mark.parametrize('remove', [
    lambda: Notification.objects.update(acknowledged_at='2027-01-01T00:00Z'), lambda: Notification.objects.all().delete(),
], ids=['read', 'deleted'])
def test_an_alert_that_was_read_or_deleted_does_not_come_back_while_the_disk_stays_low(disks, remove):
    """#932: the next tick, also one after a restart, tells nobody again."""
    disks.tick(data=9)
    remove()
    disk_alert.reset_for_tests()
    assert disks.tick(data=8) == []


def test_an_open_alert_follows_the_free_space(disks):
    """#932: the same alert with the new number, in whole GiB from 10 on; not while a low disk gives no answer."""
    disks.tick(data=9)
    alert = Notification.objects.get().pk
    assert '6.5 GiB free' in disks.tick(data=6.5)[0]
    assert '12 GiB free' in disks.tick(data=12.3)[0]
    assert '12 GiB free' in disks.tick(data=None)[0]
    assert Notification.objects.get().pk == alert


def test_real_folders_on_one_disk_make_one_sentence(disks, monkeypatch, tmp_path):
    """#932: a folder that is not there yet counts for the disk of its parent."""
    (tmp_path / 'scenes').mkdir()
    monkeypatch.setattr(disk_alert, '_disk_of', REAL_DISK_OF)
    monkeypatch.setattr(disk_reserve, 'free_bytes', lambda folder: 6 * GIB)
    disks.use({'scenes': tmp_path / 'scenes', 'pictures': tmp_path / 'later' / 'media'})
    (message,) = disks.tick()
    assert message.startswith(
        'The disk with the scenes and the finished pictures and videos is nearly full: 6.0 GiB free. Below')


def test_several_disks_share_one_alert(disks):
    """#932: a second low disk replaces the alert by one that names both; one disk with room again leaves the other."""
    disks.use(TWO_DISKS)
    (only_pictures,) = disks.tick(data=100, big=7)
    assert only_pictures.startswith('The disk with the finished pictures and videos is nearly full: 7.0 GiB free.')
    assert 'Below 1 GiB finished pictures are refused.' in only_pictures
    (both,) = disks.tick(data=6)
    assert 'the scenes' in both and '6.0 GiB' in both and '7.0 GiB' in both and 'new scenes are refused' in both
    (rest,) = disks.tick(big=50)
    assert 'pictures' not in rest and 'the scenes' in rest
    assert disks.tick(data=50) == []


def test_a_folder_that_cannot_be_read_changes_nothing_and_is_logged_once(disks, monkeypatch):
    """#932: no alert from it, an open one stays, and the log is not filled every 30 seconds."""
    logged = []
    monkeypatch.setattr(disk_alert, 'logger', logging.Logger('disk'))
    monkeypatch.setattr(disk_alert.logger, 'warning', lambda text, *args: logged.append(text % args))
    disks.use(TWO_DISKS)
    assert disks.tick(data=100, big=None) == disks.tick() == []
    assert [line for line in logged if 'cannot be read' in line] == logged and len(logged) == 1
    low = disks.tick(big=7)
    assert disks.tick(big=None) == low


def test_a_drive_that_does_not_answer_is_asked_once_and_not_waited_for(disks, monkeypatch):
    """#932: a dead network drive holds the watch for the short limit at most, and no questions pile up."""
    release, asked = threading.Event(), []

    def free_bytes(folder):
        if 'media' not in folder:
            return 6 * GIB
        asked.append(folder)
        release.wait(30)
        return None
    monkeypatch.setattr(disk_reserve, 'free_bytes', free_bytes)
    monkeypatch.setattr(disk_alert, 'PROBE_SECONDS', 1.0)
    disks.use(TWO_DISKS)
    try:
        (message,) = disks.tick()
        disks.tick()
        assert 'the scenes' in message and 'pictures' not in message
        assert asked == ['big/media']
    finally:
        release.set()
        disk_alert._probes['pictures'].join(5)


@pytest.mark.parametrize('engine, name, watched', [
    ('sqlite3', 'somewhere/db.sqlite3', True), ('sqlite3', 'file:memorydb?mode=memory', False), ('mysql', 'farm', False),
])
def test_only_a_database_file_is_watched(monkeypatch, engine, name, watched):
    """#932: the disk of a database server belongs to another program, often to another computer."""
    monkeypatch.setitem(disk_alert.settings.DATABASES, 'default', {'ENGINE': f'django.db.backends.{engine}', 'NAME': name})
    found = REAL_FOLDERS()
    assert ('database' in found) is watched
    assert {'scenes', 'uploads', 'pictures'} <= set(found)
