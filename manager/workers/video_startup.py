# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The server start hook of the build queue (Unreal sequence rendering
FR-SD-9).

:func:`on_server_start` is called once by the serving process
(``sethlans_manager.waitress_launcher.launch``, just before the listeners
start; ``--dev`` included), never from ``apps.ready()``, which also runs
for management commands, tests and the reloader's parent.  It:

1. makes the process's boot id (a UUID);
2. resets every item ASSEMBLING under another boot id to PENDING (a build
   that a stopped process left half done; a build claimed under this boot
   id is never touched);
3. settles shot discoveries whose ``shots`` job ended while no callback ran
   (``sequence_discovery.settle_open_discoveries``);
4. sweeps the media folder (``media_sweep.sweep_at_start``, video-output
   VO-DEL-6): ``.video-build/`` whole at every start (VO-ENC-7: what
   stopped builds left); and, each only once it is 30 days old
   (``media_sweep_age``, #927), the folders of deleted projects, orphan
   files of live projects and the storage folders of deleted versions
   (``sequence_delete.remove_orphan_folders``).  It runs before any build of
   this process can start: the queue does not accept work yet (the
   parts-check thread queues builds as soon as it does) and animation
   builds are started only by requests, which the listeners do not take
   yet;
5. starts the queue's thread;
6. queues every PENDING item, through ``sequence_assembly.advance`` of each
   submission that has one;
7. queues, last, the small preview pictures the last stop lost
   (``sequence_previews.queue_missing``, #861).

Each step logs and swallows its own failure, so the server still starts.
Steps 2 and 6 are tried again after a database error (#911): nothing else
would move those items before the next start.  A discovery left by step 3
is settled when it is read.
The manager runs one serving process; several would need a lease.
"""

import logging
import uuid

from django.db.models import Q

from . import video_queue
from .constants_video import VideoStatus
from .video_retry import DATABASE_ERRORS, repeat_at_start

logger = logging.getLogger(__name__)


def reset_stale(boot):
    """Step 2: items ASSEMBLING under another boot id -> PENDING; returns how many."""
    from .models import SequenceShot, SequenceSubmission
    reset = 0
    for model in (SequenceSubmission, SequenceShot):  # Submission rows before shot rows
        for item in video_queue.ITEMS:
            status = f'{item}_status'
            reset += model.objects.filter(**{status: VideoStatus.ASSEMBLING}).exclude(assembly_boot=boot).update(
                **{status: VideoStatus.PENDING})
    return reset


def pending_submissions():
    """Ids of the submissions (not canceled) with a PENDING item, or ASSEMBLING with every item final, in id order.

    The second kind is a version whose last build finished while its
    refresh did not (a crash between the two); advancing it settles it.
    """
    from .constants_sequence import SequenceStatus
    from .models import SequenceSubmission
    whole, shot = Q(status=SequenceStatus.ASSEMBLING), Q()
    for item in video_queue.ITEMS:
        whole |= Q(**{f'{item}_status': VideoStatus.PENDING})
        shot |= Q(**{f'shots__{item}_status': VideoStatus.PENDING})
    return list(SequenceSubmission.objects.filter(cancel_requested=False).filter(whole | shot).order_by(
        'pk').values_list('pk', flat=True).distinct())


def queue_pending():
    """Step 6: advance every submission with a PENDING item, again after a database error; returns how many."""
    return repeat_at_start(_advance_pending)


def _advance_pending():
    """One try of :func:`queue_pending`; the last database error is raised after every submission had its turn."""
    from .services.sequence_assembly import advance
    advanced, error = 0, None
    for submission_id in pending_submissions():
        try:
            advance(submission_id)
            advanced += 1
        except DATABASE_ERRORS as exc:
            logger.warning("Queuing the builds of sequence submission %s failed: %s", submission_id, exc)
            error = exc
        except Exception:  # noqa: BLE001 -- one bad row must not stop the others
            logger.exception("Queuing the builds of sequence submission %s failed.", submission_id)
    if error is not None:
        raise error
    return advanced


def _step(name, function, *args):
    try:
        return function(*args)
    except Exception:  # noqa: BLE001 -- the server must start
        logger.exception("Server start: %s failed.", name)
        return None


def on_server_start():
    """Start hook of the serving process; returns the boot id (the running one when called again)."""
    if video_queue.is_accepting():
        return video_queue.boot_id()
    from .services.media_sweep import sweep_at_start
    from .services.sequence_discovery import settle_open_discoveries
    from .services.sequence_previews import queue_missing
    boot = str(uuid.uuid4())
    reset = _step("resetting interrupted builds", repeat_at_start, lambda: reset_stale(boot))
    settled = _step("settling shot discoveries", settle_open_discoveries)
    _step("sweeping the media folder", sweep_at_start)
    video_queue.start(boot)
    queued = _step("queuing pending builds", queue_pending)
    previews = _step("queuing missing previews", queue_missing)
    logger.info("Build queue ready: %s builds reset, %s discoveries settled, %s versions and %s previews queued.",
                reset, settled, queued, previews)
    return boot
