# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The render history: one row for each finished try of a render job (#885).

A job knows only its last try, and nothing once it is deleted; a record keeps the names of its project, render
and machine as they were.  Written by ``services/render_records.py`` only.

``project``, ``job`` and ``worker`` have no constraint in the database, and deleting one of those rows does not
touch the records: an id whose row is gone means "deleted".  SQLite can give the id of a deleted job or machine
out again after a migration rebuilt its table, so the start of the try is part of the unique rule, and a reader
takes the job for the record's only when it is of the same project and was submitted before the try started; the
machine's name is always the copied one.  The machine filter goes by the worker's row id: if a database gives a
deleted machine's id out again, its old tries show there too, under the old name.

With a constraint every record would lock its project and worker rows, against the lock order of the writers that
take those first, and a delete would have to rewrite the whole history of a machine.  Read them with
``select_related`` or a filter, which leave a missing row out, never through the bare attribute.
"""

from django.db import models

from ..constants import Renderer


class RecordResult(models.TextChoices):
    """How a try ended.  ``handed_back``: the job went back into the queue without this try having failed it."""

    DONE = 'done', 'Done'
    FAILED = 'failed', 'Failed'
    HANDED_BACK = 'handed_back', 'Handed back'
    CANCELED = 'canceled', 'Canceled'


class PieceKind(models.TextChoices):
    """Which part of a render the job was; the numbers of the record name it."""

    IMAGE = 'image', 'Image'
    FRAME = 'frame', 'Frame'
    TILE = 'tile', 'Tile'
    FRAME_TILE = 'frame_tile', 'Tile of a frame'
    SHOTS = 'shots', 'Shots'


def _link(model):
    return models.ForeignKey(model, on_delete=models.DO_NOTHING, null=True, db_constraint=False, db_index=False,
                             related_name='+')


class RenderRecord(models.Model):
    """One try of a render job, from its claim to its end."""

    project = _link('workers.Project')
    project_name = models.CharField(max_length=40)
    job = _link('workers.Job')
    claim_generation = models.PositiveIntegerField(help_text="Which claim of the job this try was.")
    render_name = models.CharField(max_length=200, help_text="The animation, tiled image, version or single job.")
    piece_kind = models.CharField(max_length=12, choices=PieceKind.choices)
    frame = models.IntegerField(null=True, help_text="Null for the shots of a sequence.")
    tile_row = models.PositiveIntegerField(null=True, help_text="Counted from 0, as in the name of the job.")
    tile_column = models.PositiveIntegerField(null=True)
    first_shot = models.PositiveIntegerField(null=True, help_text="Counted from 1, as in the version.")
    last_shot = models.PositiveIntegerField(null=True)
    part_of_shot = models.BooleanField(default=False, help_text="The job was only a part of its one shot.")
    worker = _link('workers.Worker')
    worker_name = models.CharField(max_length=63, blank=True, default='')
    renderer = models.CharField(max_length=16, choices=Renderer.choices)
    render_engine = models.CharField(max_length=50, blank=True, default='')
    device = models.JSONField(null=True, help_text="As in the job's claim_device.")
    started_at = models.DateTimeField()
    ended_at = models.DateTimeField()
    seconds = models.IntegerField(null=True, help_text="The render time the worker reported; null when it did not.")
    result = models.CharField(max_length=12, choices=RecordResult.choices)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['job', 'claim_generation', 'started_at'],
                                    name='renderrecord_one_per_claim'),
        ]
        indexes = [
            models.Index(fields=['ended_at', 'id'], name='renderrecord_ended_idx'),
            models.Index(fields=['project', 'ended_at', 'id'], name='renderrecord_project_idx'),
            models.Index(fields=['worker', 'ended_at', 'id'], name='renderrecord_worker_idx'),
        ]

    def __str__(self):
        return f"{self.render_name} try {self.claim_generation} ({self.result})"
