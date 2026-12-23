# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Renderer fields and validation for the Job serializers (spec FR-MU-14).

``JobRendererFieldsMixin`` subclasses ``serializers.Serializer`` on
purpose: DRF's ``SerializerMetaclass`` collects declared fields only from
bases that have ``_declared_fields``, so a plain mixin's
``routing_note`` would be silently dropped.
"""

from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from shared.blend_reader.scene_warnings import needs_newer_blender

from ..constants import AssetSourceType, UnrealKind
from ..constants_scene import (
    CHOOSE_FIRST, FRAME_TOO_HIGH, MAX_BLENDER_FRAME, NEGATIVE_FRAME, UPLOAD_AGAIN, SceneKind, SceneStatus,
    needs_newer_message,
)
from ..renderers import UnsupportedRendererError, get_strategy
from ..scene_checks import job_needs_scene_guard, scene_check_error, scene_checks_apply
from ..renderers.unreal_routing import is_worker_request
from .machine_results import MachineResultSerializer, machine_results
from .machine_rows import MachineRowSerializer, expect_page_keys, job_machines
from .renderer_checks import check_immutable_and_consistent, resolve_strategy
from .validation_utils import effective_blender_version

_FEATURE_LABELS = {'tiled_job': 'Tiled jobs', 'animation': 'Animations'}


def ensure_feature_supported(asset, feature):
    """Reject a TiledJob/Animation whose asset's renderer lacks *feature*.

    Runs before the Pillow-format checks so the renderer-specific message
    wins (FR-MR-4).  ``asset`` may be ``None`` (nothing to check).

    Raises:
        rest_framework.exceptions.ValidationError: HTTP 400.
    """
    if asset is None:
        return
    strategy = resolve_strategy(asset.project.renderer)
    if not strategy.supports(feature):
        raise serializers.ValidationError(
            f"{_FEATURE_LABELS[feature]} are not supported for "
            f"{strategy.label} projects yet."
        )


_SCENE_KEYS = frozenset({'asset', 'blender_version'})
_FRAME_KEYS = ('start_frame', 'end_frame')


def _scene_error(asset, attrs, instance, request=None):
    """The SC-UP-6 refusal for ``asset``'s scene, or ``None``.

    A zip with no chosen ``.blend`` is refused whatever its status: one
    saved through the ORM has a blank status, and its worker would refuse
    every job (review D-M1).
    """
    if asset.scene_status == SceneStatus.CHOOSE or (asset.scene_kind == SceneKind.ZIP and not asset.blend_path):
        return CHOOSE_FIRST
    if not asset.scene_sha256:
        return UPLOAD_AGAIN
    info = asset.scene_info if isinstance(asset.scene_info, dict) else {}
    version = effective_blender_version(attrs, instance)
    series = getattr(version, 'series', None)
    if needs_newer_blender(info, series):
        return needs_newer_message(info.get('min_blender'), series)
    return scene_check_error(asset) if scene_checks_apply(request) else None  # UR-SC-3


def _frame_limit_errors(attrs):
    """SC-UP-7, #645: the sent frames below 0 or past Blender's last, each under its key."""
    errors = {}
    for key in _FRAME_KEYS:
        frame = attrs.get(key)
        if isinstance(frame, int) and not 0 <= frame <= MAX_BLENDER_FRAME:
            errors[key] = [NEGATIVE_FRAME if frame < 0 else FRAME_TOO_HIGH]
    return errors


def check_blender_scene(asset, attrs, instance=None, request=None):
    """Refuse a Blender job, tiled job or animation its scene cannot render (Blender scenes SC-UP-6, SC-UP-7).

    Beside ``ensure_feature_supported``, from the ``validate()`` of the
    Job, TiledJob and Animation serializers. Only a ``.blend``/``.zip``
    asset is checked; ``asset`` may be ``None`` (nothing to check). The
    scene is checked on create, and on an update that changes the asset or
    the Blender version, so a worker's status PATCH is never refused. A
    ``failed`` read still allows jobs (SC-AS-2), except for a person the
    scene checks apply to (``request``; UR-SC-3).

    Raises:
        rest_framework.exceptions.ValidationError: 400, under ``asset_id``
            and the frame keys.
    """
    asset = attrs.get('asset') or asset or getattr(instance, 'asset', None)
    if getattr(asset, 'source_type', None) != AssetSourceType.BLEND_FILE:
        return
    errors = _frame_limit_errors(attrs)
    if instance is None or _SCENE_KEYS & attrs.keys():
        message = _scene_error(asset, attrs, instance, request)
        if message is not None:
            errors['asset_id'] = [message]
    if errors:
        raise serializers.ValidationError(errors)


class JobRendererFieldsMixin(serializers.Serializer):
    """Adds ``routing_note``, ``unreal_machine_results``, ``unreal_machines`` and renderer-dispatched validate/create."""

    unreal_kind = serializers.ChoiceField(
        choices=UnrealKind.choices, read_only=True,
        help_text=(
            "'render' for a normal Unreal job; manager-created jobs are 'pilot' (a memory "
            "measurement), 'shots' (shot discovery) or 'audio' (a sound render)."
        ),
    )
    sequence_submission = serializers.PrimaryKeyRelatedField(
        read_only=True,
        help_text="Unreal sequence pieces and audio jobs: their submission (a piece may span frames).",
    )
    unreal_lead_in_frames = serializers.IntegerField(
        read_only=True,
        help_text="Unreal pieces: frames rendered before start_frame and thrown away (sequence FR-SP-4).",
    )
    unreal_machine_results = serializers.SerializerMethodField(
        help_text=(
            "Unreal render and audio jobs, for worker-token requests: the caller's own memory "
            "results that fit, one per card kind (per-machine memory test FR-MT-T-3); [] when "
            "it has none. Null for other callers and for Blender, pilot and shots jobs."
        ),
    )

    unreal_machines = serializers.SerializerMethodField(
        help_text=(
            "Unreal render and audio jobs, on GET /api/jobs/{id}/ only: every machine and card "
            "kind of the job's key with its memory test state (per-machine memory test "
            "FR-MT-U-1). Null in lists, for worker-token requests and for other jobs."
        ),
    )

    scene_guard = serializers.SerializerMethodField(
        help_text="Whether the worker checks the scene's file paths before it renders (UR-SC-4).",
    )

    routing_note = serializers.SerializerMethodField(
        help_text=(
            "Why a queued job is not being picked up by any worker, or "
            "null. Always null for worker-authenticated requests."
        ),
    )

    def get_scene_guard(self, obj) -> bool:
        return job_needs_scene_guard(obj)

    def get_routing_note(self, obj) -> str | None:
        """Delegate to the job's renderer strategy (FR-RT-9)."""
        try:
            strategy = get_strategy(obj.renderer)
        except UnsupportedRendererError:
            return None
        request = self.context.get('request')
        if strategy.supports('pilot_measurement') and (request is None or not is_worker_request(request)):
            # FR-MT-U-2, NF-3: the page's keys are read in one query.
            expect_page_keys(self, obj)
        return strategy.routing_note(obj, self.context)

    @extend_schema_field(MachineRowSerializer(many=True, allow_null=True))
    def get_unreal_machines(self, obj):
        """The machine list of the job's key (detail only, never for workers)."""
        return job_machines(self, obj)

    @extend_schema_field(MachineResultSerializer(many=True, allow_null=True))
    def get_unreal_machine_results(self, obj):
        """The caller's fits results of the job's key (one query per response)."""
        request = self.context.get('request')
        if request is None or not is_worker_request(request):
            return None
        return machine_results(self, obj, request.user.worker_profile)

    def validate_for_renderer(self, data):
        """Generic checks, then the strategy of the job's renderer.

        On update the strategy comes from ``instance.renderer``, never
        from the request (FR-MU-12).
        """
        check_immutable_and_consistent(self.instance, data)
        asset = data.get('asset') or self.instance.asset
        renderer = (
            self.instance.renderer if self.instance is not None
            else asset.project.renderer
        )
        request = self.context.get('request')
        by_worker = request is not None and is_worker_request(request)
        return resolve_strategy(renderer).validate_job(data, asset, self.instance, by_worker=by_worker)

    def create(self, validated_data):
        """Insert the job with the project locked first, then the hook (FR-PM-10)."""
        asset = validated_data['asset']
        strategy = resolve_strategy(asset.project.renderer)
        with strategy.locked_write(asset.project):
            job = super().create(strategy.prepare_job_create(validated_data, asset))
            strategy.after_job_create(job)
        return job
