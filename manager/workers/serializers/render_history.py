# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The render history in the API (#885)."""

from rest_framework import serializers

from ..constants import Renderer
from ..constants_project_cards import RenderKind
from ..models import Project, RecordResult, Worker
from ..ownership import OwnedRelatedField
from ..services.render_history import DEFAULT_DAYS, read_place
from ..services.render_records import RECORDS_KEPT_DAYS
from .machine_facts import hides_machines
from .project_cards import media_address
from .rendered_on import RenderedOnFields


class RenderHistoryQuerySerializer(serializers.Serializer):
    """The query of ``render-history/``."""

    limit = serializers.IntegerField(
        required=False, default=50, min_value=1, max_value=100, help_text="At most this many tries.")
    cursor = serializers.CharField(
        required=False, max_length=64, help_text="'next' of the page before; keep the other parameters the same.")
    since = serializers.DateTimeField(
        required=False,
        help_text=f"Only tries that ended at this time or later; {DEFAULT_DAYS} days ago when left out, and never "
                  f"before the {RECORDS_KEPT_DAYS} days that are kept.")
    project = OwnedRelatedField(
        queryset=Project.objects.all(), pk_field=serializers.UUIDField(), required=False,
        help_text="Only tries of this project.")
    machine = serializers.UUIDField(
        required=False, help_text="Only tries on the machine with this uuid; admins only.")
    result = serializers.ChoiceField(
        choices=RecordResult.choices, required=False, help_text="Only tries that ended like this.")
    search = serializers.CharField(
        required=False, allow_blank=True, max_length=100,
        help_text="Only tries with this text in the name of the project or the render; for admins also of the machine.")

    def validate_cursor(self, text):
        try:
            return read_place(text)
        except ValueError:
            raise serializers.ValidationError("Not a place in this list.") from None

    def validate_machine(self, uuid):
        """The id of the machine; a person is told the same whether it exists or not."""
        if hides_machines(self.context):
            raise serializers.ValidationError("Only an admin can choose a machine.")
        pk = Worker.objects.filter(uuid=uuid).values_list('pk', flat=True).first()
        if pk is None:
            raise serializers.ValidationError("No such machine.")
        return pk


class RenderHistoryEntrySerializer(RenderedOnFields):
    """One try of an image, frame, tile or sequence piece that ended."""

    id = serializers.IntegerField(help_text="Names the try.")
    project = serializers.UUIDField(allow_null=True, help_text="Id of its project; null once that is deleted.")
    project_name = serializers.CharField(help_text="The project's name when the try ended.")
    render_kind = serializers.ChoiceField(choices=RenderKind.choices, help_text="What the render is.")
    render = serializers.CharField(
        allow_null=True, help_text="Id of that animation, tiled job, job or sequence submission, as text; null once the "
                                   "piece is deleted.")
    render_name = serializers.CharField(help_text="The render's name when the try ended.")
    job = serializers.IntegerField(allow_null=True, help_text="Id of the piece's job; null once that is deleted.")
    piece = serializers.CharField(
        allow_null=True, help_text="'Frame 12', 'Tile 1, 2', 'Frame 12, tile 1, 2', 'Shot 3', 'Shots 3 to 5' or 'Part of "
                                   "shot 3'; a tile by its row and column, counted from 0. Null for a single image.")
    thumbnail = serializers.SerializerMethodField(
        help_text="Address of a small preview of what this try rendered; null when there is none (any more).")
    result = serializers.ChoiceField(
        choices=RecordResult.choices,
        help_text="done; failed; handed_back (the machine gave it back or was lost, and it waited for another one); "
                  "canceled (also when it was deleted while it rendered).")
    tried_again = serializers.BooleanField(
        allow_null=True, help_text="For a failed try: true when the piece went back into the queue afterwards, false when "
                                   "it stayed failed, or was deleted before its next try ended. Null for other results.")
    renderer = serializers.ChoiceField(choices=Renderer.choices, help_text="The renderer.")
    started_at = serializers.DateTimeField(help_text="When a machine took it.")
    ended_at = serializers.DateTimeField(help_text="When it ended.")
    render_time_seconds = serializers.IntegerField(
        allow_null=True, help_text="The rendering time the machine reported; null when it reported none.")
    machine = serializers.CharField(
        allow_null=True, help_text="The machine's name when the try ended; null for users who are not admins.")

    rendered_on = serializers.CharField(
        allow_null=True, help_text="The graphics card or cards this try was claimed for, or 'Processor'; null when it "
                                   "cannot be said (see 'rendered_on_unknown') and for users who are not admins.")

    def get_thumbnail(self, entry) -> str | None:
        return media_address(entry['thumbnail'], self.context)


class RenderHistorySerializer(serializers.Serializer):
    """A page of the history, the newest end first."""

    since = serializers.DateTimeField(help_text="The start of the period that was read; send it with the next page.")
    kept_days = serializers.IntegerField(help_text="A try is removed from the history after this many days.")
    next = serializers.CharField(allow_null=True, help_text="'cursor' of the next page; null on the last one.")
    results = RenderHistoryEntrySerializer(many=True, help_text="The tries of this page.")
