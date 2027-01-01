# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The estimate fields of the API (#857), read once per response for all its rows.

The mixins subclass ``serializers.Serializer`` so that DRF collects their declared field.
"""

from rest_framework import serializers

from ..renderers.unreal_routing import is_worker_request
from ..services.render_estimates import percents_of, seconds_left_of
from .machine_results import response_rows


def _from_response(serializer, row, key, load):
    """``row``'s value from the response's ``{pk: value}``, loaded with ``load(rows)`` for all its rows at once."""
    values = serializer.context.setdefault(key, {})
    if row.pk not in values:
        rows = response_rows(serializer, row)
        found = load(rows)
        values.update({item.pk: found.get(item.pk) for item in rows})
    return values[row.pk]


class TimeLeftMixin(serializers.Serializer):
    """Adds ``estimated_seconds_left``; ``time_left_column`` is the ``Job`` column that links to the row."""

    time_left_column = None

    estimated_seconds_left = serializers.SerializerMethodField(
        help_text=(
            "Estimated seconds until the running and waiting pictures are rendered, rounded; without failed, "
            "canceled or paused ones, joining tiles, sound or video. Null before the first piece is finished, "
            "while nothing of it renders, and while a paused project or queue holds waiting pieces."
        ),
    )

    def get_estimated_seconds_left(self, obj) -> int | None:
        column = self.time_left_column
        return _from_response(self, obj, f'_time_left_{column}',
                              lambda rows: seconds_left_of(column, [row.pk for row in rows]))


class WorkerRunningJobSerializer(serializers.Serializer):
    """One job a machine renders now, in the worker list (OpenAPI schema only)."""

    id = serializers.IntegerField(help_text="The job's id; a card that holds it has it as job_id.")
    project_id = serializers.UUIDField()
    project_name = serializers.CharField()
    estimated_percent = serializers.IntegerField(
        allow_null=True, help_text="As on the job: 0 to 95, null without an estimate.")
    is_render = serializers.BooleanField(
        help_text="False for a memory test, a sound job or a shot discovery of an Unreal project.")
    piece = serializers.CharField(
        allow_null=True,
        help_text="Which part of its render it is: 'Frame 12', 'Tile 1, 2' (row and column, counted from 0), 'Frame 12, "
                  "tile 1, 2', or for a sequence the shot, 'first to last' when the piece covers several. 'Memory test', "
                  "'Sound' or 'Reading the shots' when it is no render; null for an image of its own.")
    thumbnail = serializers.URLField(
        allow_null=True, help_text="Address of the newest finished picture of the same render; null when it has none.")
    card_keys = serializers.ListField(
        child=serializers.CharField(), allow_null=True,
        help_text="The graphics cards the job was claimed for, by their keys in the machine's card_status; a card may be "
                  "gone from there since. [] for the processor; null when it is not known (the worker did not say, or "
                  "Eevee and Workbench, which do not follow the chosen card).")


class JobEstimateMixin(serializers.Serializer):
    """Adds ``estimated_percent`` to a job; a worker's own requests never carry it."""

    estimated_percent = serializers.SerializerMethodField(
        help_text=(
            "Estimated progress (0 to 95) of a rendering frame, tile or sequence piece, from the time the "
            "finished pieces of the same render took. Null for any other job and before the first piece is "
            "finished. Left out for a worker's own requests."
        ),
    )

    def _for_worker(self):
        request = self.context.get('request')
        return request is not None and is_worker_request(request)

    def get_estimated_percent(self, obj) -> int | None:
        return None if self._for_worker() else _from_response(self, obj, '_estimated_percents', percents_of)

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if self._for_worker():
            data.pop('estimated_percent', None)
        return data
