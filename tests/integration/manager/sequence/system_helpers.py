# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared helpers for the tests of one shot on one operating system (#751).  Not a test module.

:func:`split_version` makes a version of one 6-frame shot, ``sh010``, cut
into three 2-frame pieces, and one short shot.  A machine of a system is
:func:`machine`: ready for Unreal, with a ``fits`` result of the pieces' key.
"""

from datetime import timedelta

from django.utils import timezone

from workers.models import Job, Project, SequenceSubmission, UnrealMeasurement, Worker

from ..machine_test_helpers import heartbeat
from ..unreal_helpers import caps
from ..unreal_pilot_helpers import claim, fits_record, ready_worker
from .build_helpers import version
from .submission_helpers import piece_body, pieces_of, post_piece, small_shots_body, upload_all

LINUX, WINDOWS = 'linux', 'windows'
# ``is_split`` of a freed shot (the DONE piece keeps its mark, the waiting ones are free) and of one left alone.
OPEN, KEPT = [True, False, False], [True, True, True]
LONG_SHOT = [['sh010', 0, 6], ['sh020', 6, 8]]
TWO_SYSTEMS = "Shot sh010 was finished on two systems (Linux and Windows); look at it closely."
NOTE = ("The shots of this version were rendered on two systems (Linux and Windows); their pictures can differ "
        "slightly.")


def split_version(admin_client, asset, worker, client, **overrides):
    """A version without sound whose first shot is cut into three pieces; ``worker`` reads the shots."""
    Project.objects.filter(pk=asset.project_id).update(unreal_piece_seconds=1)
    asset.project.refresh_from_db()
    body = small_shots_body(playback_range=[0, 8], shots=LONG_SHOT, frame_rate=[2, 1])
    return version(admin_client, asset, worker, client, body, **{'sound': False, **overrides})


def split_pieces(submission):
    """The pieces of the long shot by frame."""
    return [piece for piece in pieces_of(submission) if piece.end_frame < 6]


def on_system(worker, system, **capabilities):
    """Make ``worker`` ready for Unreal on ``system``."""
    ready_worker(worker)
    Worker.objects.filter(pk=worker.pk).update(unreal_ready_at=timezone.now())
    return report(worker, system=system, **capabilities)


def report(worker, *, stopped_cards=None, refused_assets=None, **capabilities):
    """Store a capability report of ``worker``."""
    stored = caps(**capabilities)
    if stopped_cards is not None:
        stored['stopped_cards'] = stopped_cards
    if refused_assets is not None:
        stored['refused_assets'] = refused_assets
    Worker.objects.filter(pk=worker.pk).update(unreal_capabilities=stored)
    worker.refresh_from_db()
    return worker


def fits(submission, *workers):
    """A ``fits`` result of the pieces' key for each worker."""
    submission.refresh_from_db()
    for worker in workers:
        fits_record(submission.asset, submission.piece_target_sha256, worker)


def pair_of(worker, submission):
    """``worker``'s current result of the pieces' key, as a queryset."""
    return UnrealMeasurement.objects.filter(
        worker=worker, target_sha256=submission.piece_target_sha256, current=True)


def set_state(submission, worker, **fields):
    """Change ``worker``'s current result of the pieces' key."""
    assert pair_of(worker, submission).update(**fields)


def take(client, piece, worker):
    resp = claim(client, piece, worker)
    assert resp.status_code == 200, resp.data
    piece.refresh_from_db()
    return piece


def render(client, piece, worker):
    """Claim, upload and finish ``piece``."""
    take(client, piece, worker)
    upload_all(client, piece)
    resp = post_piece(client, piece, piece_body(piece))
    assert resp.status_code == 200, resp.data
    piece.refresh_from_db()
    assert piece.status == 'DONE'
    return piece


def done(piece, system):
    """Mark ``piece`` DONE on ``system`` without its frames."""
    Job.objects.filter(pk=piece.pk).update(status='DONE', unreal_system=system)


def unseen(worker, minutes):
    """Nothing was heard from ``worker`` for ``minutes``."""
    at = timezone.now() - timedelta(minutes=minutes)
    Worker.objects.filter(pk=worker.pk).update(last_seen=at, unreal_ready_at=at)


def not_ready(worker, minutes):
    """``worker`` still sends heartbeats, but was last ready for Unreal ``minutes`` ago."""
    Worker.objects.filter(pk=worker.pk).update(
        last_seen=timezone.now(), unreal_ready_at=timezone.now() - timedelta(minutes=minutes))


def beat(client, worker, capture):
    """A heartbeat of ``worker``, its sweeps included."""
    return heartbeat(client, worker, capture)


def warnings_of(submission):
    return SequenceSubmission.objects.values_list('warnings', flat=True).get(pk=submission.pk)


def is_split(submission):
    """Which pieces of the long shot still belong to one system, by frame."""
    rows = Job.objects.filter(sequence_submission=submission, unreal_kind='render', end_frame__lt=6)
    return [value is not None for value in rows.order_by('start_frame').values_list('unreal_split_shot', flat=True)]
