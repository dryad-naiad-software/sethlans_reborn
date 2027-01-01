# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The "disk nearly full" alert, a step of the worker watch (#932).

Every tick asks for the free space of the folders the manager writes to
(:func:`folders`). A disk counts as low below ``disk_reserve.ALERT_BELOW``
and until more than ``ALERT_CLEARED_ABOVE`` is free again. There is one alert
for the manager: it names every low disk by what lies on it, never by a path.
Its text follows the free space while it is open. When a further disk becomes
low, a new alert takes its place.

``ManagerSettings.low_disk_areas`` keeps which folders were low, so an alert
an admin read or deleted does not come back at the next tick or start.

A folder can be on a network drive that no longer answers. Each is asked in a
thread of its own; the watch waits ``PROBE_SECONDS`` for all of them together,
and neither asks nor waits again while the last question to a folder hangs. A folder whose free
space is not known changes nothing and is logged once.
"""
import logging
import os
import threading
import time
from pathlib import Path

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from sethlans_manager import disk_reserve
from sethlans_manager.body_limits import GIB

from ..constants_worker import NotificationKind
from ..models import ManagerSettings, Notification

logger = logging.getLogger(__name__)

PROBE_SECONDS = 2.0
LINK = '/projects'
SCENES, UPLOADS, PICTURES, DATABASE = 'scenes', 'uploads', 'pictures', 'database'
_NAMES = {
    SCENES: 'the scenes', UPLOADS: 'the arriving uploads',
    PICTURES: 'the finished pictures and videos', DATABASE: 'the database',
}

_probes = {}  # area -> the thread that asks for its free space
_unreadable = set()  # the areas whose missing answer is in the log already


def folders():
    """``{area: folder}`` of what the manager writes; a database on a server of its own is not ours to watch."""
    found = {SCENES: settings.SCENE_ROOT, UPLOADS: settings.FILE_UPLOAD_TEMP_DIR, PICTURES: settings.MEDIA_ROOT}
    database = settings.DATABASES['default']
    name = str(database['NAME'])
    if database['ENGINE'].endswith('sqlite3') and not name.startswith((':memory:', 'file:')):
        found[DATABASE] = Path(name).parent
    return found


def _disk_of(folder):
    """What tells the disk of ``folder`` (its nearest existing parent) from another one."""
    for level in (Path(folder), *Path(folder).parents):
        try:
            return os.stat(level).st_dev
        except OSError:
            continue
    return str(folder)


def _probe(area, folder, answer):
    try:
        free = disk_reserve.free_bytes(folder)
        if free is not None:
            answer.append((_disk_of(folder), free))
    except Exception as exc:  # noqa: BLE001 - no answer: the folder counts as unreadable
        logger.debug("Asking for the free space of the disk with %s failed: %s", _NAMES[area], type(exc).__name__)


def _ask(areas):
    """``{area: (disk, free bytes)}`` of the areas that answered in time."""
    answers = {}
    for area, folder in areas.items():
        running = _probes.get(area)
        if running is not None and running.is_alive():
            continue  # its last question hangs: neither asked nor waited for again
        answers[area] = []
        _probes[area] = threading.Thread(
            target=_probe, args=(area, folder, answers[area]), name=f'free-space-{area}', daemon=True)
        _probes[area].start()
    until = time.monotonic() + PROBE_SECONDS
    for area in answers:
        _probes[area].join(max(0.0, until - time.monotonic()))
    known = {area: answer[0] for area, answer in answers.items() if answer}
    for area in areas:
        if area in known:
            _unreadable.discard(area)
        elif area not in _unreadable:
            _unreadable.add(area)
            logger.warning("The free space of the disk with %s cannot be read: no alert when it is nearly full.",
                           _NAMES[area])
    return known


def _disks(known):
    """``[(areas on it, free bytes)]``, one entry per disk."""
    disks = {}
    for area, (disk, free) in known.items():
        names, least = disks.get(disk, ([], free))
        disks[disk] = ([*names, area], min(least, free))
    return list(disks.values())


def _is_low(names, free, before):
    if free < disk_reserve.ALERT_BELOW:
        return True
    return free <= disk_reserve.ALERT_CLEARED_ABOVE and not before.isdisjoint(names)


def _listed(names):
    words = [_NAMES[name] for name in names]
    return ' and '.join(filter(None, [', '.join(words[:-1]), words[-1]]))


def _effect(low):
    """What happens when the low areas fill up further."""
    uploads = disk_reserve.RESERVE_FOR_UPLOADS // GIB
    if UPLOADS in low:
        return f'Below {uploads} GiB new scenes are refused.'
    if PICTURES in low:
        return f'Below {disk_reserve.RESERVE_FOR_RESULTS // GIB} GiB finished pictures are refused.'
    return 'Once it is full, Sethlans can save nothing more.'


def _room(free):
    """Whole GiB from 10 on, so that the text of an open alert does not change at every tick."""
    size = free / GIB
    return f'{size:.0f} GiB' if size >= 10 else f'{size:.1f} GiB'


def _message(low_disks):
    parts = [f'The disk with {_listed(names)} is nearly full: {_room(free)} free.' for names, free in low_disks]
    low = {name for names, _free in low_disks for name in names}
    return ' '.join([*parts, _effect(low), 'Delete old renders or projects, or give the disk more space.'])


def _save(before, after, low_disks):
    """Keep the new state, and raise, reword or clear the alert with it."""
    with transaction.atomic():
        ManagerSettings.objects.filter(pk=1).update(low_disk_areas=','.join(sorted(after)))
        open_alerts = Notification.objects.filter(
            kind=NotificationKind.DISK_LOW, acknowledged_at__isnull=True)
        if after - before:
            message = _message(low_disks)
            open_alerts.update(acknowledged_at=timezone.now())
            Notification.objects.create(kind=NotificationKind.DISK_LOW, message=message, link=LINK)
            logger.warning("%s", message)
        elif not after:
            open_alerts.update(acknowledged_at=timezone.now())
        elif low_disks:
            open_alerts.update(message=_message(low_disks))


def check_disks():
    """Raise or clear the alert for what is free now."""
    stored = ManagerSettings.objects.filter(pk=1).values_list('low_disk_areas', flat=True).first()
    if stored is None:
        return
    before = set(filter(None, stored.split(',')))
    areas = folders()
    known = _ask(areas)
    low_disks = [(names, free) for names, free in _disks(known) if _is_low(names, free, before)]
    after = {name for names, _free in low_disks for name in names}
    after |= {area for area in before if area in areas and area not in known}  # not known: as it was
    if after != before:
        _save(before, after, low_disks)
    elif low_disks and after == {name for names, _free in low_disks for name in names}:  # every low disk answered
        message = _message(low_disks)
        Notification.objects.filter(kind=NotificationKind.DISK_LOW, acknowledged_at__isnull=True).exclude(
            message=message).update(message=message)


def reset_for_tests():
    """Forget the running questions and what was logged."""
    _probes.clear()
    _unreadable.clear()
