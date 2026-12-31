# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pictures of one render for the strip of its page (#867): a few, evenly chosen among the finished ones.

* An animation: its finished frames; in tiles, the joined ones.
* An Unreal sequence version: one picture for each finished piece, its last frame (#861).
* A tiled job: the joined image; a single job: its image.  Nothing before that.

The database numbers the finished frames and gives only the chosen ones, so a long animation costs no
memory here.  Each picture has the ``id`` of the row it belongs to (:func:`picture_file`), and ``large`` says
whether a larger picture can be made of it (#873).
"""

from uuid import UUID

from django.db.models import F, Q, Window
from django.db.models.functions import RowNumber

from ..constants import UnrealKind
from ..constants_project_cards import RenderKind
from ..models import AnimationFrame, AnimationFrameStatus, Job, JobStatus, SequenceFrame, TiledJob, TiledJobStatus
from . import large_pictures
from . import project_card_queries as queries
from .project_cards import count_renders, queue_is_paused


_MAX_ID = 2 ** 63 - 1


def _row_id(kind, text):
    """The primary key ``text`` names, or ``None``: a UUID for a tiled job, else a number."""
    try:
        pk = UUID(text) if kind == RenderKind.TILED else int(text)
    except ValueError:
        return None
    if isinstance(pk, int) and not 0 < pk <= _MAX_ID:  # the database driver cannot take it
        return None
    return pk


def find_render(project_id, kind, render_id):
    """The row of the project's render, or ``None``; ``render_id`` is text from the address."""
    pk = _row_id(kind, render_id)
    if pk is None:
        return None
    extra = ('output_file',) if kind in (RenderKind.TILED, RenderKind.SINGLE) else ()
    rows = queries.render_rows(kind, [pk], queue_is_paused(), extra)
    return next((row for row in rows if row['project_ref'] == project_id), None)


def places(finished, limit):
    """The 1-based places of ``limit`` evenly spread rows among ``finished``, the first and the last included."""
    if finished <= limit:
        return list(range(1, finished + 1))
    if limit == 1:
        return [finished]
    return [1 + number * (finished - 1) // (limit - 1) for number in range(limit)]


def with_newest(chosen, newest):
    """``chosen`` with the place ``newest`` in it: it replaces its nearest neighbour, never the first place."""
    if newest in chosen:
        return chosen
    if len(chosen) == 1:
        return [newest]
    nearest = min(chosen[1:], key=lambda place: abs(place - newest))
    return sorted(newest if place == nearest else place for place in chosen)


def _frames(kind, row):
    """``(rows, number column, pk of the one that finished last)`` of the finished pictures of a render."""
    pieces = Job.objects.filter(
        unreal_kind=UnrealKind.RENDER, status=JobStatus.DONE, **{queries.SOURCES[kind].column: row['pk']})
    last = pieces.order_by(F('completed_at').desc(nulls_last=True), '-pk')
    if row.get('tiling_config', 'NONE') != 'NONE':
        frames = AnimationFrame.objects.filter(animation=row['pk'], status=AnimationFrameStatus.DONE)
        newest = last.filter(animation_frame__status=AnimationFrameStatus.DONE).values_list('animation_frame', flat=True)
        return frames, 'frame_number', newest.first()
    return pieces, 'start_frame' if kind == RenderKind.ANIMATION else 'end_frame', last.values_list('pk', flat=True).first()


def _chosen_frames(kind, row, limit):
    rows, number, newest = _frames(kind, row)
    placed = rows.order_by().annotate(_place=Window(RowNumber(), order_by=[F(number).asc(), F('pk').asc()]))
    chosen = places(rows.count(), limit)
    if not chosen:
        return []
    columns = ('pk', '_place', number, 'thumbnail', 'output_file')
    wanted = Q(_place__in=chosen) | Q(pk=newest)
    found = {place: (pk, frame, thumbnail, file)
             for pk, place, frame, thumbnail, file in placed.filter(wanted).values_list(*columns)}
    last = next((place for place, (pk, *_) in found.items() if pk == newest), chosen[-1])
    return [found[place] for place in with_newest(chosen, last) if place in found]


def _piece_files(chosen):
    """``{(job id, frame number): file name}`` of the pictures of these pieces (one query)."""
    rows = SequenceFrame.objects.filter(
        job__in=[pk for pk, *_ in chosen], frame_number__in=[frame for _pk, frame, *_ in chosen])
    return {(job, frame): name for job, frame, name in rows.order_by().values_list('job_id', 'frame_number', 'file')}


def _picture(pk, frame, thumbnail, file):
    stored = Job(output_file=file or None).output_file  # every result lies in the same storage
    return {'id': pk, 'frame': frame, 'thumbnail': thumbnail or None, 'image': file or None,
            'large': large_pictures.can_make(stored)}


def picture_file(kind, row, picture_id):
    """The stored result behind one picture of a :func:`find_render` row, or ``None``.

    ``picture_id`` is text from the address: the id of the frame, the job or the piece, or of the tiled or
    single image itself.
    """
    pk = _row_id(kind, picture_id)
    if pk is None:
        return None
    if kind in (RenderKind.TILED, RenderKind.SINGLE):
        model, ready = (TiledJob, TiledJobStatus.DONE) if kind == RenderKind.TILED else (Job, JobStatus.DONE)
        rows = model.objects.filter(pk=pk, status=ready) if pk == row['pk'] else model.objects.none()
    else:
        rows, *_ = _frames(kind, row)
        rows = rows.order_by().filter(pk=pk)
    if kind == RenderKind.SEQUENCE:
        rows = SequenceFrame.objects.filter(job__in=rows, frame_number=F('job__end_frame'))
        found = rows.only('file').first()
        return found.file if found and found.file else None
    found = rows.only('output_file').first()
    return found.output_file if found and found.output_file else None


def pictures_of(kind, row, limit):
    """``{'total', 'done', 'pictures'}`` of a :func:`find_render` row; the names are storage names."""
    if kind in (RenderKind.TILED, RenderKind.SINGLE):
        ready = row['status'] == JobStatus.DONE and bool(row['output_file'])
        pictures = [_picture(row['pk'], None, row['thumbnail'], row['output_file'])] if ready else []
        return {'total': 1, 'done': len(pictures), 'pictures': pictures}
    pieces, (total, done, *_) = count_renders(kind, [row])[row['pk']]
    chosen = _chosen_frames(kind, row, limit)
    if kind == RenderKind.SEQUENCE:
        files, total, done = _piece_files(chosen), pieces.total, pieces.done
        chosen = [(pk, frame, thumbnail, files.get((pk, frame))) for pk, frame, thumbnail, _file in chosen]
    return {'total': total, 'done': done, 'pictures': [_picture(*picture) for picture in chosen]}
