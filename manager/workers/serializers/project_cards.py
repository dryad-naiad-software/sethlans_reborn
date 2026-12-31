# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The project card in the API (#859): ``current_render``, ``renders_total`` and ``last_activity``.

Read once per response for all its projects (``services/project_cards.py``).  A connected computer (the
Blender add-on, the Unreal plugin) and a worker get a project without these fields.
"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..client_token_scope import client_token_of
from ..constants_project_cards import RenderKind, RenderState, RenderUnit
from ..models import Job
from ..renderers.unreal_routing import is_worker_request
from ..services.project_cards import cards_of
from .machine_results import response_rows

CARD_FIELDS = ('current_render', 'renders_total', 'last_activity')
CARDS_KEY = '_project_cards'
ORDERINGS = ('-last_activity', 'last_activity', 'name', '-name', '-created_at', 'created_at')


def shows_cards(request):
    """Whether this caller gets the card fields; a call without a request is internal and does."""
    return request is None or (client_token_of(request) is None and not is_worker_request(request))


def media_address(name, context):
    """The address of the stored picture ``name``, absolute in a request; ``None`` without a name."""
    if not name:
        return None
    url = Job._meta.get_field('thumbnail').storage.url(name)
    request = context.get('request')
    return url if request is None else request.build_absolute_uri(url)


class ProjectListQuerySerializer(serializers.Serializer):
    """The query of the project list; ignored for a connected computer."""

    state = serializers.ListField(
        child=serializers.ChoiceField(choices=RenderState.choices), required=False,
        help_text="Only projects whose current render has this state; repeat it for several. "
                  "A project without renders has no state.")
    search = serializers.CharField(
        required=False, allow_blank=True, max_length=100, help_text="Only projects whose name contains this text.")
    ordering = serializers.ChoiceField(
        choices=ORDERINGS, required=False,
        help_text="The order, a leading '-' for descending; newest created first when left out.")
    limit = serializers.IntegerField(
        required=False, min_value=1, max_value=10_000,
        help_text="At most this many projects, the first ones of the order.")


class CurrentRenderSerializer(serializers.Serializer):
    """The render a project shows: the newest that renders, else the newest open one, else the last to end."""

    kind = serializers.ChoiceField(
        choices=RenderKind.choices,
        help_text="An animation, a tiled image, a single image (a job of its own) or an Unreal sequence version.")
    id = serializers.CharField(help_text="The id of that animation, tiled job, job or sequence submission, as text.")
    name = serializers.CharField(help_text="Its name.")
    state = serializers.ChoiceField(
        choices=RenderState.choices,
        help_text=(
            "rendering; waiting (nothing rendered yet); paused (the render, the project or the queue is paused and "
            "nothing of it renders); assembling (tiles are joined, or the sound or a video is made); failed (it "
            "ended with failed pieces, or could not be put together); canceled; done."
        ),
    )
    done = serializers.IntegerField(help_text="Finished frames, tiles, images or shots.")
    total = serializers.IntegerField(
        help_text="All of them; 0 for an Unreal sequence whose shots are still being read.")
    failed = serializers.IntegerField(help_text="Failed ones; canceled ones are not counted.")
    unit = serializers.ChoiceField(choices=RenderUnit.choices, help_text="What done, total and failed count.")
    thumbnail = serializers.SerializerMethodField(
        help_text="Address of the newest finished picture of this render that has a thumbnail, else of the "
                  "project's newest one; null when there is none.")
    estimated_seconds_left = serializers.IntegerField(
        allow_null=True,
        help_text="Estimated seconds until its pictures are rendered, as on the animation, tiled job or sequence "
                  "itself; null for a single image and while there is no estimate.")
    finished_at = serializers.DateTimeField(
        allow_null=True,
        help_text="When it ended; null while it is open, and for one that cannot finish because a piece was deleted.")

    def get_thumbnail(self, render) -> str | None:
        return media_address(render['thumbnail'], self.context)


class ProjectCardMixin(serializers.Serializer):
    """Adds the card to a project; subclasses ``Serializer`` so that DRF collects the declared fields."""

    current_render = serializers.SerializerMethodField(
        help_text="The render that says how the project stands; null for a project without renders. "
                  "Left out for connected computers.")
    renders_total = serializers.SerializerMethodField(
        help_text="How many animations, tiled images, single images and Unreal sequence versions the project has. "
                  "Left out for connected computers.")
    last_activity = serializers.SerializerMethodField(
        help_text="When something was last created, started or ended in the project. "
                  "Left out for connected computers.")

    def get_fields(self):
        fields = super().get_fields()
        if not shows_cards(self.context.get('request')):
            for name in CARD_FIELDS:
                fields.pop(name, None)
        return fields

    def _card(self, project):
        cards = self.context.setdefault(CARDS_KEY, {})
        if project.pk not in cards:
            cards.update(cards_of(row for row in response_rows(self, project) if row.pk not in cards))
        return cards[project.pk]

    @extend_schema_field(CurrentRenderSerializer(allow_null=True))
    def get_current_render(self, obj):
        render = self._card(obj)['current_render']
        return None if render is None else CurrentRenderSerializer(render, context=self.context).data

    def get_renders_total(self, obj) -> int:
        return self._card(obj)['renders_total']

    @extend_schema_field(serializers.DateTimeField())
    def get_last_activity(self, obj):
        return serializers.DateTimeField().to_representation(self._card(obj)['last_activity'])
