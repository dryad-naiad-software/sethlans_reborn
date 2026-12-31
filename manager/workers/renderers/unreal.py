# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unreal Engine renderer strategy (Unreal foundation FR-MR-8).

Phase 1 renders one Unreal still per job from a project archive on the
farm's Sethlans share.  The rules live in three modules this class
delegates to:

* ``unreal_validation`` -- projects (exact supported build, CVars) and
  shared-project assets (share-relative paths, mandatory pins);
* ``unreal_settings`` -- the strict ``render_settings`` schema and the
  single-frame still rules;
* ``unreal_routing`` -- the worker-poll filter, the claim check and the
  routing note (exact build, the manager's share, VRAM).

Unreal jobs are reconciled after a worker restart, may be released by
their worker, accept a repeated claim by their assignee, and restrict
worker PATCHes to ``UNREAL_WORKER_PATCH_FIELDS``.  Tiled jobs and
animations are not supported yet (FR-MR-4).
"""

from contextlib import contextmanager

from django.db import transaction

from ..constants import AssetSourceType, Renderer
from ..models.workers import reported_unreal_system
from .base import RendererStrategy
from .unreal_routing import unreal_claim_rejection, unreal_poll_q, unreal_routing_note
from .unreal_settings import prepare_unreal_job, validate_unreal_job
from .unreal_validation import validate_unreal_asset, validate_unreal_project

# FR-RT-14's Unreal worker PATCH allowlist, applied on top of (never
# instead of) ``WORKER_PATCH_FIELDS`` (#217), which bounds every worker
# PATCH.  An earlier set also listed ``started_at``; it is dropped because #217
# does not allow it (the worker never sends it).  A unit test keeps this
# a subset of ``WORKER_PATCH_FIELDS`` plus ``WORKER_REPORT_ONLY_FIELDS``
# (RT-12 ``failure_kind``, #858 ``completed_at``).
UNREAL_WORKER_PATCH_FIELDS = frozenset({
    'status', 'last_output', 'error_message', 'completed_at',
    'render_time_seconds', 'failure_kind',
})


_SUPPORTED_FEATURES = frozenset({'pilot_measurement'})


class UnrealStrategy(RendererStrategy):
    """Rules for Unreal projects, shared-project assets and Unreal jobs."""

    renderer = Renderer.UNREAL
    source_type = AssetSourceType.SHARED_PROJECT
    label = 'Unreal'

    def validate_project(self, attrs, instance):
        return validate_unreal_project(attrs, instance)

    def prepare_project_create(self, validated):
        validated['blender_version'] = None
        return validated

    def validate_asset(self, attrs, instance):
        return validate_unreal_asset(attrs, instance)

    def validate_job(self, attrs, asset, instance, by_worker=False):
        return validate_unreal_job(attrs, instance)

    def prepare_job_create(self, validated, asset):
        return prepare_unreal_job(validated, asset)

    def poll_q(self, params, worker=None):
        return unreal_poll_q(params, worker)

    def claim_rejection(self, worker, job):
        return unreal_claim_rejection(worker, job)

    def note_claim(self, worker, job):
        job.unreal_system = reported_unreal_system(worker.unreal_capabilities)

    def routing_note(self, job, context):
        return unreal_routing_note(job, context)

    def describe_asset(self, asset):
        return f"Archive: {asset.archive_path} ({asset.uproject_path})"

    def supports(self, feature):
        return feature in _SUPPORTED_FEATURES

    def idempotent_reclaim(self):
        return True

    def worker_patch_allowed_fields(self):
        return UNREAL_WORKER_PATCH_FIELDS

    def requeue_on_worker_restart(self):
        return True

    def supports_release(self):
        return True

    # -- Measured-peak gate (FR-PM-2, FR-PM-7, FR-PM-10) ----------------
    # The pilot service is imported at call time: it imports the registry.

    def lock_for_write(self, project):
        from ..services.unreal_pilot import lock_project
        return lock_project(project)

    @contextmanager
    def locked_write(self, project):
        with transaction.atomic():
            yield self.lock_for_write(project)

    def after_job_create(self, job):
        from ..services.unreal_pilot import ensure_pilot_for_job
        ensure_pilot_for_job(job, reason='job')

    def after_job_update(self, job, changed):
        if 'render_settings' in changed:
            from ..services.unreal_pilot import ensure_pilot_for_job
            ensure_pilot_for_job(job, reason='job_update')

    def after_asset_create(self, asset):
        from ..services.unreal_pilot import ensure_pilots_for_queued
        ensure_pilots_for_queued(asset.project, reason='asset', asset=asset)

    def after_project_update(self, project, changed):
        if 'unreal_cvar_overrides' in changed:
            from ..services.unreal_pilot import ensure_pilots_for_queued
            ensure_pilots_for_queued(project, reason='cvars')

    def project_measurement(self, project, context):
        from .unreal_project_measurement import project_summary
        return project_summary(project, context)
