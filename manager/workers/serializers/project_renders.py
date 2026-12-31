# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The renders of one project and the pictures of one of them, in the API (#867)."""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from ..constants import JobPriority
from ..constants_project_cards import RenderAction, RenderState, RenderVideos
from .project_cards import CurrentRenderSerializer, media_address
from .rendered_on import RenderedOnFields


class ProjectRendersQuerySerializer(serializers.Serializer):
    """The query of ``projects/<id>/renders/``."""

    limit = serializers.IntegerField(
        required=False, default=25, min_value=1, max_value=1000, help_text="At most this many renders.")


class RenderPicturesQuerySerializer(serializers.Serializer):
    """The query of a render's ``pictures/``."""

    limit = serializers.IntegerField(
        required=False, default=12, min_value=1, max_value=60, help_text="At most this many pictures.")


class RenderPiecesQuerySerializer(serializers.Serializer):
    """The query of a render's ``pieces/``."""

    limit = serializers.IntegerField(
        required=False, default=25, min_value=1, max_value=100, help_text="At most this many pieces.")
    offset = serializers.IntegerField(
        required=False, default=0, min_value=0, max_value=1_000_000, help_text="How many pieces to pass over first.")
    state = serializers.ChoiceField(
        choices=[(RenderState.FAILED.value, RenderState.FAILED.label)], required=False,
        help_text="failed: only the pieces that failed.")


class RenderSizeSerializer(serializers.Serializer):
    """A picture size in pixels."""

    width = serializers.IntegerField(help_text="Pixels.")
    height = serializers.IntegerField(help_text="Pixels.")


class ProjectRenderSerializer(CurrentRenderSerializer):
    """One render of the project: the fields of ``current_render``, and what its page shows besides."""

    thumbnail = serializers.SerializerMethodField(
        help_text="Address of the newest finished picture of this render that has a thumbnail; null when it has none.")
    submitted_at = serializers.DateTimeField(help_text="When it was created.")
    started_at = serializers.DateTimeField(
        allow_null=True, help_text="When its first frame, tile or piece started; null before that.")
    render_time_seconds = serializers.IntegerField(
        allow_null=True, help_text="Rendering time of its finished parts added together; null before the first one.")
    priority = serializers.ChoiceField(choices=JobPriority.choices, help_text="0 Low, 1 Normal, 2 High, 3 Urgent.")
    size = serializers.SerializerMethodField(
        help_text="Size of its pictures; null when neither the render nor its scene says it.")
    machines = serializers.ListField(
        child=serializers.CharField(), allow_null=True,
        help_text="Names of the machines that rendered or render its pictures; null for users who are not admins.")
    videos = serializers.ChoiceField(
        choices=RenderVideos.choices,
        help_text="none (no video was asked for); building (one is asked for and not there yet, also while the "
                  "pictures still render); ready or failed (the newest one). A canceled animation gets none.")
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=RenderAction.choices),
        help_text=(
            "What this caller can do with it now, each one route of the animation, tiled job, job or sequence "
            "submission: pause (pause/); resume (unpause/); cancel (cancel/: what waits or renders ends, what is "
            "finished stays); retry (requeue/: render the failed or missing parts again, it answers 'requeued' 0 when "
            "it finds none; for a sequence shots/{index}/rerender/ of each failed shot); retry_assembly "
            "(retry-assembly/, admins, when tiles could not be joined); delete (DELETE); download (download/ of an "
            "animation, download-frames/ of a sequence, for a tiled or single image the 'image' of pictures/); "
            "priority (priority/). The route decides again when it is called."
        ))
    reason = serializers.CharField(
        allow_null=True, help_text="Why it failed, or why its video failed; null when nothing failed.")
    first_failure = serializers.CharField(
        allow_null=True, help_text="While the render still goes on: its first frame, tile or shot that failed, and why "
                                   "('Frame 12: ...'); null when none did, and once it has ended ('reason' says it then).")

    @extend_schema_field(RenderSizeSerializer(allow_null=True))
    def get_size(self, render):
        size = render['size']
        return None if size is None else {'width': size[0], 'height': size[1]}


class ProjectRendersSerializer(serializers.Serializer):
    """The renders of a project, the one of its card first, then the newest."""

    count = serializers.IntegerField(help_text="How many renders the project has, those beyond the limit included.")
    results = ProjectRenderSerializer(many=True, help_text="The renders.")


class RenderPictureSerializer(serializers.Serializer):
    """One finished picture."""

    frame = serializers.IntegerField(
        allow_null=True, help_text="Its frame number; null for a tiled or single image.")
    thumbnail = serializers.SerializerMethodField(help_text="Address of its small preview; null when it has none.")
    image = serializers.SerializerMethodField(help_text="Address of the picture in full size; null when it has no file.")
    large = serializers.SerializerMethodField(
        help_text="Address of a JPEG of it of at most 1280 pixels, made when it is asked for; null when there is none: "
                  "for a format like EXR or HDR, a picture that is far too large or too tall, or a missing file.")

    def get_thumbnail(self, picture) -> str | None:
        return media_address(picture['thumbnail'], self.context)

    def get_image(self, picture) -> str | None:
        return media_address(picture['image'], self.context)

    def get_large(self, picture) -> str | None:
        return self.context['large_address'](picture['id']) if picture['large'] else None


class RenderPicturesSerializer(serializers.Serializer):
    """Pictures of one render, evenly chosen among the finished ones, in frame order."""

    total = serializers.IntegerField(
        help_text="How many pictures the render makes: its frames, 1 for a tiled or single image, for a sequence one "
                  "for each piece it is rendered in (0 while its shots are being read).")
    done = serializers.IntegerField(help_text="How many of them are finished.")
    pictures = RenderPictureSerializer(
        many=True, help_text="At most 'limit' of the finished ones, always the first and the one finished last "
                             "(with a limit of 1 only that one). For a sequence, the last frame of each piece.")


class RenderPieceSerializer(RenderedOnFields):
    """One frame or tile of a render; a frame whose finished tiles could not be joined is a piece too."""

    id = serializers.CharField(help_text="Names the piece within its render.")
    job = serializers.IntegerField(
        allow_null=True, help_text="Id of its job, for the routes of 'actions'; null for a frame whose tiles could not "
                                   "be joined: 'retry' and 'retry_assembly' of the render put that right, "
                                   "unless a tile was deleted.")
    name = serializers.CharField(
        help_text="'Frame 12', 'Tile 1, 2' or 'Frame 12, tile 1, 2'; a tile by its row and column, counted from 0.")
    state = serializers.ChoiceField(
        choices=RenderState.choices, help_text="What happens with it now, or how it ended; paused also while the "
                                               "project or the whole queue is paused.")
    thumbnail = serializers.SerializerMethodField(help_text="Address of its small preview; null when it has none.")
    image = serializers.SerializerMethodField(help_text="Address of its picture in full size; null when it has none.")
    render_time_seconds = serializers.IntegerField(
        allow_null=True, help_text="How long it rendered; null before it is done.")
    attempt_note = serializers.CharField(
        allow_null=True, help_text="Earlier tries, for example 'Retry 1 of 2'; for admins also the machines it failed on. "
                                   "Null when there were none to tell of.")
    reason = serializers.CharField(allow_null=True, help_text="Why it failed; null unless it failed.")
    machine = serializers.CharField(
        allow_null=True, help_text="Name of the machine that renders or rendered it; null for users who are not admins.")
    actions = serializers.ListField(
        child=serializers.ChoiceField(choices=RenderAction.choices),
        help_text="What this caller can do with it now: cancel (jobs/{job}/cancel/) or retry (jobs/{job}/requeue/). "
                  "The route decides again when it is called.")

    def get_thumbnail(self, piece) -> str | None:
        return media_address(piece['thumbnail'], self.context)

    def get_image(self, piece) -> str | None:
        return media_address(piece['image'], self.context)


class RenderPiecesSerializer(serializers.Serializer):
    """A page of the frames or tiles of one render, in the order of frame and tile place."""

    count = serializers.IntegerField(
        help_text="How many there are on all pages; of the failed ones when only those are asked for.")
    results = RenderPieceSerializer(many=True, help_text="The pieces of this page.")
