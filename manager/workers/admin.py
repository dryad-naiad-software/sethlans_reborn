# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

from django import forms
from django.contrib import admin

from .constants import PILOT_TARGET_FIELDS, AssetSourceType, UnrealKind
from .constants_scene import SceneKind
from .models import Worker, Job, Animation, Asset, SupportedBlenderVersion
from .scene_files import kind_from_head, read_head
from .services.job_kind_rules import is_piece
from .worker_states import eligible_q


class EligibleFilter(admin.SimpleListFilter):
    """Workers that may take work: accepted and not disabled (WM-ST-3)."""

    title = 'eligible'
    parameter_name = 'eligible'

    def lookups(self, request, model_admin):
        return [('yes', 'Eligible'), ('no', 'Not eligible')]

    def queryset(self, request, queryset):
        if self.value() == 'yes':
            return queryset.filter(eligible_q())
        if self.value() == 'no':
            return queryset.exclude(eligible_q())
        return queryset


@admin.register(SupportedBlenderVersion)
class SupportedBlenderVersionAdmin(admin.ModelAdmin):
    list_display = ('series', 'resolved_version', 'is_default', 'added_at')
    list_filter = ('is_default',)
    ordering = ('major', 'minor')


@admin.register(Worker)
class WorkerAdmin(admin.ModelAdmin):
    list_display = ('name', 'hostname', 'ip_address', 'os', 'last_seen', 'approval', 'disabled_at')
    list_filter = ('os', 'approval', EligibleFilter)
    search_fields = ('name', 'hostname', 'ip_address')
    ordering = ('name_key',)
    # The card report is self-reported and the dismissals are written only
    # under the row lock by the dismiss and card-choice actions (worker card
    # selection D24).  The approval, disable, offline, identity and name
    # fields are written only by their own actions (WM-ST-2), and ``user`` is
    # linked by enrollment: none is edited here.
    readonly_fields = (
        'card_status', 'card_alert_dismissals',
        'card_choice_request', 'card_choice_issued', 'card_choice_outcome',
        'user', 'uuid', 'name', 'name_key', 'name_request_seq', 'approval',
        'accepted_at', 'accepted_by', 'disabled_at', 'disabled_by', 'offline_since',
        'machine_id_hash', 'enroll_ip', 'first_ip', 'hold', 'first_seen',
    )

    def has_add_permission(self, request):
        """No admin add: workers enroll themselves (WM-ENR-1)."""
        return False

    def has_delete_permission(self, request, obj=None):
        """No admin delete: Remove on the Workers page requeues the jobs first (WM-ADM-3)."""
        return False

    def get_actions(self, request):
        """Drop the bulk delete action (WM-ST-2)."""
        actions = super().get_actions(request)
        actions.pop('delete_selected', None)
        return actions

    def save_model(self, request, obj, form, change):
        """On a change, write only the edited fields (D24).

        A full ``save()`` would write back the read-only card fields as the
        form loaded them, without the row lock: it could restore a withdrawn
        request, drop a newer one, or roll back the issued ids or dismissals.
        """
        if not change:
            super().save_model(request, obj, form, change)
        elif form.changed_data:
            obj.save(update_fields=form.changed_data)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'status', 'assigned_worker', 'submitted_at',
        'start_frame', 'end_frame', 'blender_version', 'animation',
    )
    list_filter = ('status', 'assigned_worker', 'blender_version', 'animation')
    search_fields = ('name',)
    date_hierarchy = 'submitted_at'
    ordering = ('-submitted_at',)
    # ``renderer`` is derived from the project and ``engine_build`` is
    # pinned at submission (spec FR-MR-3, FR-MU-3): never edited here.
    # ``unreal_kind`` is set only by the manager (pilot jobs, FR-PM-9), as
    # are a sequence piece's submission and lead-in (sequence D2).
    readonly_fields = (
        'submitted_at', 'started_at', 'completed_at',
        'last_output', 'error_message', 'renderer', 'engine_build',
        'unreal_kind', 'sequence_submission', 'unreal_lead_in_frames',
    )

    def get_readonly_fields(self, request, obj=None):
        """A manager-created job's target and status are manager-owned (FR-PM-9, FR-RT-14, D12).

        Sequence pieces too: an edit would re-key them or set DONE without ``piece-result/``.
        """
        fields = tuple(super().get_readonly_fields(request, obj))
        if obj is not None and (obj.unreal_kind != UnrealKind.RENDER or is_piece(obj)):
            fields += tuple(f for f in PILOT_TARGET_FIELDS + ('status',) if f not in fields)
        return fields


@admin.register(Animation)
class AnimationAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'status', 'start_frame', 'end_frame',
        'submitted_at', 'completed_at',
    )
    list_filter = ('status',)
    search_fields = ('name',)
    date_hierarchy = 'submitted_at'
    ordering = ('-submitted_at',)
    readonly_fields = ('submitted_at', 'completed_at')


ADMIN_BLEND_ONLY = "The admin takes a .blend file only; upload a .zip scene through the API."


class AssetAdminForm(forms.ModelForm):
    """Require a ``.blend`` file for new ``blend_file`` assets.

    ``Asset.blend_file`` is ``blank=True`` (shared-project assets have no
    file), so the model form alone would accept a ``.blend`` asset with
    none.  The API enforces the same rule in ``AssetSerializer.get_fields``.
    A scene file is never replaced (Blender scenes SC-UP-3), so the change
    form has no file field and needs none.  The admin takes a plain
    ``.blend`` only (by its first bytes): a zip needs the API's zip checks
    and a chosen ``.blend``, which the admin cannot give (review D-M1).
    """

    class Meta:
        model = Asset
        fields = '__all__'

    def clean(self):
        cleaned = super().clean()
        source_type = cleaned.get('source_type', AssetSourceType.BLEND_FILE)
        adding = self.instance.pk is None
        uploaded = cleaned.get('blend_file')
        if adding and source_type == AssetSourceType.BLEND_FILE:
            if not uploaded:
                self.add_error('blend_file', "A .blend file asset requires a file.")
            elif kind_from_head(read_head(uploaded)) != SceneKind.BLEND:
                self.add_error('blend_file', ADMIN_BLEND_ONLY)
        return cleaned


@admin.register(Asset)
class AssetAdmin(admin.ModelAdmin):
    """Assets; a scene file has no URL (SceneStorage), so it is shown by name only.

    The scene columns are written by the API's upload, choose-blend and
    read-scene (SC-AS-2); a scene added here gets its kind, size and hash
    at save but is not read (``models.scene_fill``).
    """
    form = AssetAdminForm
    list_display = ('name', 'file_name', 'scene_status', 'created_at')
    search_fields = ('name',)
    date_hierarchy = 'created_at'
    readonly_fields = (
        'stored_file', 'scene_kind', 'scene_sha256', 'scene_size', 'file_name', 'blend_path',
        'blend_candidates', 'scene_status', 'scene_info', 'scene_error',
    )

    @admin.display(description='Stored scene file')
    def stored_file(self, obj):
        return obj.blend_file.name if obj and obj.blend_file else ''

    def get_exclude(self, request, obj=None):
        """The change form has no file field: a scene is never replaced, and it has no URL to show."""
        exclude = tuple(super().get_exclude(request, obj) or ())
        return exclude + ('blend_file',) if obj is not None else exclude
