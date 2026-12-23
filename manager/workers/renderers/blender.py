# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender renderer strategy: a pure delegation of the pre-renderer behavior.

Unreal foundation spec FR-MR-9.  Every message, error key and body shape
here is the one the API returned before the renderer abstraction, which
``tests/integration/manager/test_renderer_blender_invariance.py`` pins.
The only additions are rejections of the Unreal-only keys
(``engine_build``, ``unreal_cvar_overrides``, the archive fields), which
no Blender payload sent before (FR-MU-8, FR-MU-13, FR-MU-4 mirrors), and
of the experimental Cycles feature set on Blender 5.0 and later (#244).
"""

import re
from pathlib import Path

from django.db.models import Q
from rest_framework.exceptions import ValidationError

from ..constants import AssetSourceType, CyclesFeatureSet, RenderEngine, RenderSettings, Renderer
from .. import roles
from ..constants_scene import FRAME_RANGE, MAX_BLENDER_FRAME
from ..models import JobStatus, SupportedBlenderVersion
from .base import RendererStrategy
from .blender_tail import tail_exclusion_q
from .unreal_routing import is_worker_request

VERSION_REGEX = re.compile(r'^\d+\.\d+\.\d+$')
MAX_AVAILABLE_VERSIONS = 20

# Asset fields that only shared-project (Unreal) assets may carry.
ARCHIVE_FIELDS = (
    'archive_path', 'uproject_path', 'archive_sha256',
    'overlay_path', 'overlay_sha256',
)
_SUPPORTED_FEATURES = frozenset({'tiled_job', 'animation'})
# A job update touching any of these re-derives ``cycles.feature_set`` (review m1).
_FEATURE_SET_KEYS = frozenset({'cycles_feature_set', 'blender_version', 'asset', 'render_engine', 'render_settings'})
_KEY = RenderSettings.CYCLES_FEATURE_SET


def feature_set_settings(attrs, instance):
    """``render_settings`` with ``cycles.feature_set`` as the job's fields say (SC-FM-3, #244, review m1).

    The tiled-job and animation views' rule: no key on Blender 5.0 and
    later (a raw one is removed too), the job's value for a Cycles job that
    is not ``SCENE``, else the settings as they are. On an update, a key
    equal to the job's old non-``SCENE`` value is the one this rule put
    there, so it is removed first and derived again.
    """
    from ..serializers.validation_utils import blender_has_cycles_feature_set, effective_blender_version

    def value(name, default):
        return attrs.get(name, getattr(instance, name, default))
    settings = dict(value('render_settings', None) or {})
    old = getattr(instance, 'cycles_feature_set', CyclesFeatureSet.SCENE)
    if old != CyclesFeatureSet.SCENE and settings.get(_KEY) == old:
        settings.pop(_KEY)
    feature_set = value('cycles_feature_set', CyclesFeatureSet.SCENE)
    if not blender_has_cycles_feature_set(effective_blender_version(attrs, instance)):
        settings.pop(_KEY, None)
    elif value('render_engine', RenderEngine.CYCLES) == RenderEngine.CYCLES and feature_set != CyclesFeatureSet.SCENE:
        settings[_KEY] = feature_set
    return settings


def _check_single_frame(attrs, instance):
    """Refuse a frame range on a standalone Blender job (#551); an update that sets no frame is left alone.

    A frame below 0 or past Blender's last is left to ``check_blender_scene`` (SC-UP-7, #645).
    """
    if instance is not None and not {'start_frame', 'end_frame'} & attrs.keys():
        return
    start = attrs.get('start_frame', getattr(instance, 'start_frame', 1))
    end = attrs.get('end_frame', getattr(instance, 'end_frame', 1))
    sent = (attrs[key] for key in ('start_frame', 'end_frame') if key in attrs)
    if start != end and all(0 <= frame <= MAX_BLENDER_FRAME for frame in sent):
        raise ValidationError({'end_frame': [FRAME_RANGE]})


class BlenderStrategy(RendererStrategy):
    """Rules for Blender projects, ``.blend`` assets and Blender jobs."""

    renderer = Renderer.BLENDER
    source_type = AssetSourceType.BLEND_FILE
    label = 'Blender'

    def validate_project(self, attrs, instance):
        errors = {}
        if attrs.get('engine_build'):
            errors['engine_build'] = ["Not applicable to Blender projects."]
        if attrs.get('unreal_cvar_overrides', {}) != {}:
            errors['unreal_cvar_overrides'] = ["Not applicable to Blender projects."]
        if errors:
            raise ValidationError(errors)
        return attrs

    def prepare_project_create(self, validated):
        # Formerly ``ProjectViewSet.perform_create``; still raised from
        # ``serializer.create()``, so ordering and the list-shaped body hold.
        if SupportedBlenderVersion.objects.count() == 0:
            raise ValidationError(
                "At least one supported Blender version must be "
                "configured before creating projects."
            )
        # Formerly ``ProjectSerializer.create``.
        if 'blender_version' not in validated:
            default = SupportedBlenderVersion.objects.filter(
                is_default=True,
            ).first()
            if not default:
                raise ValidationError({
                    'blender_version': (
                        "No default Blender version is configured. "
                        "Please create a supported version first."
                    ),
                })
            validated['blender_version'] = default
        return validated

    def validate_asset(self, attrs, instance):
        project = attrs.get('project') or getattr(instance, 'project', None)
        if project is not None and project.renderer != self.renderer:
            raise ValidationError({'source_type': [
                f"{AssetSourceType(self.source_type).label} assets require "
                f"a {self.label} project."
            ]})
        errors = {
            field: ["Not applicable to .blend file assets."]
            for field in ARCHIVE_FIELDS if attrs.get(field)
        }
        if errors:
            raise ValidationError(errors)
        return attrs

    def validate_job(self, attrs, asset, instance, by_worker=False):
        # Imported here: importing the serializers package from this
        # registry would be circular (the serializers import the registry).
        # Resolved through ``serializers.jobs`` at call time, where the
        # check lived before, so patches of that name still apply.
        from ..serializers import jobs as job_serializers
        from ..serializers.output_pattern import validate_output_pattern_location
        from ..serializers.validation_utils import validate_cycles_feature_set
        if attrs.get('engine_build'):
            raise ValidationError({'engine_build': ["Not applicable to Blender jobs."]})
        if not by_worker:  # a worker's admin-field refusal keeps its own shape
            _check_single_frame(attrs, instance)  # #551
        validate_output_pattern_location(attrs)  # UR-SC-1, also on an update
        job_serializers.validate_output_pattern_extension(attrs)
        # #244: no experimental feature set on Blender 5.0 and later.
        validate_cycles_feature_set(attrs, instance)
        if instance is not None and _FEATURE_SET_KEYS & attrs.keys():
            # Review m1: an update never leaves a stale feature-set key behind.
            settings = feature_set_settings(attrs, instance)
            if settings != attrs.get('render_settings', instance.render_settings):
                attrs['render_settings'] = settings
        return attrs

    def prepare_job_create(self, validated, asset):
        """A Cycles job with a feature set other than ``SCENE`` sends it (Blender scenes SC-FM-3).

        As the tiled-job and animation views do for their child jobs; never
        on Blender 5.0 and later (#244; a raw key is removed, review m1),
        and never for ``SCENE`` (:func:`feature_set_settings`).
        """
        settings = feature_set_settings(validated, None)
        if settings != (validated.get('render_settings') or {}):
            validated['render_settings'] = settings
        return validated

    def poll_q(self, params, worker=None):
        """Blender jobs whose effective resolved version the poll's ``available_versions`` holds exactly.

        BS-MGR-15: the job's own version, or with none its project's,
        must be one of the reported ``X.Y.Z`` versions, so the poll agrees
        with :meth:`claim_rejection`. A poll without the parameter matches
        no Blender job. A worker poll with ``free_devices`` also leaves out the
        jobs the tail rule holds (:func:`.blender_tail.tail_exclusion_q`).
        """
        q = Q(renderer=self.renderer)
        param = params.get('available_versions')
        if not param:
            return q & Q(pk__in=[])

        versions = [v.strip() for v in param.split(',') if v.strip()]
        if len(versions) > MAX_AVAILABLE_VERSIONS:
            raise ValidationError(
                f"Maximum {MAX_AVAILABLE_VERSIONS} versions allowed."
            )
        for v in versions:
            if not VERSION_REGEX.match(v):
                raise ValidationError(f"Invalid version format: {v}")

        versions_q = q & (
            Q(blender_version__resolved_version__in=versions)
            | Q(
                blender_version__isnull=True,
                asset__project__blender_version__resolved_version__in=versions,
            )
        )
        return versions_q & tail_exclusion_q(params, worker)  # TL-1..TL-6

    def claim_rejection(self, worker, job):
        effective = job.effective_blender_version
        if effective and not worker.has_blender_version(effective.resolved_version):
            return (
                "Worker does not have required Blender "
                f"version {effective.resolved_version} installed."
            )
        # BM-18: after the version check (a missing version is the more useful message).
        from ..services.benchmark_gate import NO_BENCHMARKED_DEVICE, has_cleared_device  # services import the registry
        if not has_cleared_device(worker, job.render_device):
            return NO_BENCHMARKED_DEVICE
        return None

    def routing_note(self, job, context):
        """RT-9: a QUEUED job that failed on a machine waits for another one; null for a worker's request."""
        if job.status != JobStatus.QUEUED:
            return None
        request = context.get('request')
        if request is not None and is_worker_request(request):
            return None
        from ..services.job_retry import MAX_RETRIES, join_names  # services import the renderer registry
        names = [row.worker_name for row in sorted(job.failures.all(), key=lambda row: (row.failed_at, row.pk))]
        if not names:
            return None
        if request is not None and not roles.sees_machines(getattr(request, 'user', None)):  # UR-OW-7: no names
            return f"Retry {len(names)} of {MAX_RETRIES}: waiting for another machine."
        return f"Retry {len(names)} of {MAX_RETRIES}: waiting for a machine other than {join_names(names)}."

    def describe_asset(self, asset):
        return f"File: {Path(asset.blend_file.name).name}"

    def supports(self, feature):
        return feature in _SUPPORTED_FEATURES

    def idempotent_reclaim(self):
        return False

    def worker_patch_allowed_fields(self):
        return None

    def requeue_on_worker_restart(self):
        # #247: a restarted worker runs none of its Blender jobs, and the
        # worker lists every claimed Blender job in ``active_job_ids`` from
        # the claim until its report and upload are done.
        return True

    def supports_release(self):
        return False

    # Measured-peak hooks: no-ops, so Blender writes take no new lock.
    def lock_for_write(self, project):
        return None

    def after_job_create(self, job):
        return None

    def after_job_update(self, job, changed):
        return None

    def after_asset_create(self, asset):
        return None

    def after_project_update(self, project, changed):
        return None

    def project_measurement(self, project, context):
        return None
