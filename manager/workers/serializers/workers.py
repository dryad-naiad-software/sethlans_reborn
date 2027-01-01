# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Serializer for the Worker model.
"""

from datetime import timedelta

from django.utils import timezone
from drf_spectacular.utils import extend_schema_field, inline_serializer
from rest_framework import serializers

from shared.version import get_version

from ..constants import WORKER_STALENESS_SECONDS, WorkerStatus
from ..constants_unreal import UNREAL_SYSTEM_VALUES
from ..constants_worker import WorkerApproval, WorkerShownStatus
from ..models import Worker
from ..services.render_estimates import with_percents
from ..services.verify_code import worker_verify_code
from .project_cards import media_address
from .render_estimates import WorkerRunningJobSerializer
from .worker_benchmarks import WorkerBenchmarkItemSerializer, display_items
from .worker_card_schemas import (
    CardChoiceOutcomeField, CardChoiceRequestField, CardStatusField,
    card_alert_dismissals_field,
)

# OpenAPI shapes of the self-reported JSON fields (spec FR-RT-7, FR-RT-16).
# Every key is optional: a worker that never reported stores {}, and
# older workers omit share/share_reachable.
_UNREAL_CAPABILITIES_SCHEMA = inline_serializer('WorkerUnrealCapabilities', {
    'schema': serializers.IntegerField(required=False),
    'enabled': serializers.BooleanField(required=False),
    'disabled_reason': serializers.CharField(required=False),
    'installs': serializers.ListField(required=False, child=inline_serializer('WorkerUnrealInstall', {
        'build': serializers.CharField(required=False),
        'supported': serializers.BooleanField(required=False),
        'source': serializers.ChoiceField(choices=['launcher', 'config'], required=False),
    })),
    'share': serializers.CharField(required=False),
    'share_reachable': serializers.BooleanField(required=False),
    'system': serializers.ChoiceField(
        choices=UNREAL_SYSTEM_VALUES, required=False,
        help_text="The operating system the worker renders Unreal jobs on; '' when it did not say."),
    'stopped_cards': serializers.ListField(
        child=serializers.CharField(), required=False,
        help_text="The card keys the worker renders no Unreal job on until it restarts."),
    'refused_assets': serializers.ListField(
        child=serializers.IntegerField(), required=False,
        help_text="The ids of the assets whose Unreal jobs the worker refuses until it restarts."),
}, required=False)
# The ``gpu_memory.source`` names (gpu-memory-reader, FR-GH-6): one sorted
# tuple, pinned as ``WorkerGpuMemorySourceEnum`` in ``ENUM_NAME_OVERRIDES``.
GPU_MEMORY_SOURCE_CHOICES = ('amdgpu-sysfs', 'mixed', 'nvidia-smi', 'override', 'pdh')
_GPU_MEMORY_SCHEMA = inline_serializer('WorkerGpuMemory', {
    'schema': serializers.IntegerField(required=False),
    'source': serializers.ChoiceField(choices=GPU_MEMORY_SOURCE_CHOICES, required=False),
    'age_s': serializers.IntegerField(required=False),
    'capabilities': inline_serializer('WorkerGpuMemoryCapabilities', {
        'card': serializers.BooleanField(),
        'process': serializers.BooleanField(),
        'shared': serializers.BooleanField(required=False),
    }, required=False, allow_null=True),
    'gpus': serializers.ListField(required=False, child=inline_serializer('WorkerGpuMemoryEntry', {
        'card_key': serializers.CharField(required=False, allow_null=True),
        'index': serializers.IntegerField(required=False),
        'name': serializers.CharField(required=False),
        'total_mb': serializers.IntegerField(required=False),
        'used_mb': serializers.IntegerField(required=False),
        'sethlans_used_mb': serializers.IntegerField(required=False, allow_null=True),
        'other_used_mb': serializers.IntegerField(required=False, allow_null=True),
    })),
}, required=False)


@extend_schema_field(_UNREAL_CAPABILITIES_SCHEMA)
class UnrealCapabilitiesField(serializers.JSONField):
    """Self-reported Unreal capabilities (``{}`` when never reported)."""


@extend_schema_field(_GPU_MEMORY_SCHEMA)
class GpuMemoryField(serializers.JSONField):
    """Self-reported per-GPU memory reading (``{}`` when never reported)."""


class WorkerSerializer(serializers.ModelSerializer):
    """
    Serializer for the `Worker` model.

    ``boot_id`` is deliberately not exposed (spec FR-RT-8, NF-8), nor is
    ``card_choice_issued`` (worker card selection FR-CM-14, C-13): every
    field here also reaches the worker in the heartbeat answer.  Likewise
    ``machine_id_hash``, ``name_key``, ``name_request_seq`` and ``first_ip``
    (worker management WM-ST-5).  ``accepted_by`` and ``disabled_by`` are
    usernames, so a caller that lists workers uses ``select_related`` for
    them; the heartbeat answer leaves them out (``WorkerAnswerSerializer``).
    """
    has_token = serializers.SerializerMethodField()
    disabled = serializers.SerializerMethodField()
    verify_code = serializers.SerializerMethodField()
    accepted_by = serializers.SlugRelatedField(slug_field='username', read_only=True, allow_null=True)
    disabled_by = serializers.SlugRelatedField(slug_field='username', read_only=True, allow_null=True)
    last_heartbeat = serializers.DateTimeField(
        source='last_seen', read_only=True,
    )
    status = serializers.SerializerMethodField()
    unreal_capabilities = UnrealCapabilitiesField(read_only=True)
    gpu_memory = GpuMemoryField(read_only=True)
    card_status = CardStatusField()
    card_alert_dismissals = card_alert_dismissals_field()
    card_choice_request = CardChoiceRequestField()
    card_choice_outcome = CardChoiceOutcomeField()
    benchmark_display = serializers.SerializerMethodField()
    version_status = serializers.SerializerMethodField()
    running_jobs = serializers.SerializerMethodField(help_text=(
        "What the machine renders now, in the order the jobs were claimed, whatever its cards report; [] when nothing "
        "runs. "
        "Worker list only; null in every other answer."))

    class Meta:
        model = Worker
        fields = [
            'id', 'uuid', 'name', 'hostname', 'ip_address', 'os', 'last_seen',
            'last_heartbeat', 'available_tools', 'ui_url',
            'has_token', 'cpu_name', 'gpu_name', 'status',
            'schedule_config', 'ui_cert_fingerprint',
            'unreal_capabilities', 'gpu_memory',
            'card_status', 'card_alert_dismissals',
            'card_choice_request', 'card_choice_outcome',
            'blender_platform',
            'approval', 'accepted_at', 'accepted_by', 'disabled', 'disabled_at', 'disabled_by',
            'offline_since', 'hold', 'first_seen', 'enroll_ip', 'verify_code', 'set_up_with_manager',
            'benchmark_display', 'software_version', 'version_status', 'running_jobs',
        ]
        read_only_fields = [
            'uuid', 'name', 'hostname', 'approval', 'hold', 'accepted_at', 'disabled_at',
            'offline_since', 'first_seen', 'enroll_ip', 'verify_code', 'set_up_with_manager',
            'last_seen', 'last_heartbeat', 'has_token',
            'schedule_config', 'ui_cert_fingerprint',
            'unreal_capabilities', 'gpu_memory',
            'card_status', 'card_alert_dismissals',
            'card_choice_request', 'card_choice_outcome',
            'blender_platform', 'software_version',
        ]

    @extend_schema_field(serializers.ChoiceField(choices=WorkerShownStatus.choices))
    def get_status(self, obj):
        """Return the shown status, the first match winning (WM-ST-5).

        PENDING, DISABLED, OFFLINE (a stale ``last_seen``, not ``offline_since``),
        the hold (PAUSED, OUTSIDE_HOURS, IN_USE), RENDERING, then IDLE.  A row that
        never reported keeps its stored OFFLINE.
        """
        if obj.approval == WorkerApproval.PENDING:
            return WorkerShownStatus.PENDING.value
        if obj.disabled_at is not None:
            return WorkerShownStatus.DISABLED.value
        now = self.context.get('now') or timezone.now()
        if not obj.last_seen or (now - obj.last_seen) > timedelta(seconds=WORKER_STALENESS_SECONDS):
            return WorkerShownStatus.OFFLINE.value
        if obj.hold:
            return obj.hold.upper()
        if obj.status in (WorkerStatus.RENDERING, WorkerStatus.OFFLINE):
            return obj.status
        return WorkerShownStatus.IDLE.value

    @extend_schema_field(serializers.ChoiceField(choices=['same', 'different', 'unknown']))
    def get_version_status(self, obj):
        """Return whether the worker's version equals the manager's (FR-VC-4); exact, no older/newer."""
        if not obj.software_version:
            return 'unknown'
        return 'same' if obj.software_version == get_version() else 'different'

    @extend_schema_field(WorkerBenchmarkItemSerializer(many=True, allow_null=True))
    def get_benchmark_display(self, obj):
        """Return the speed items (BM-16); ``None`` unless the list passes ``farm_speeds`` in the context."""
        farm_speeds = self.context.get('farm_speeds')
        return None if farm_speeds is None else display_items(obj, farm_speeds)

    @extend_schema_field(WorkerRunningJobSerializer(many=True, allow_null=True))
    def get_running_jobs(self, obj):
        """Return the machine's running jobs (#868); ``None`` unless the list passes ``running_jobs`` in the context."""
        running = self.context.get('running_jobs')
        if running is None:
            return None
        return [{**job, 'thumbnail': media_address(job['thumbnail'], self.context)} for job in running.get(obj.pk, [])]

    def get_verify_code(self, obj) -> str | None:
        """Return the verify code (WM-ID-5); the answer gives the caller's token in the context."""
        return worker_verify_code(obj, self.context.get('token_key'))

    def get_disabled(self, obj) -> bool:
        """Return whether an admin disabled the worker."""
        return obj.disabled_at is not None

    def to_representation(self, instance):
        """A worker waiting for approval shows no ``ui_url`` (WM-ST-5).

        The worker list's cards show the estimated progress of the job they hold (#857).
        """
        data = super().to_representation(instance)
        if data.get('running_jobs') and data.get('card_status'):
            data['card_status'] = with_percents(data['card_status'], data['running_jobs'])
        if instance.approval == WorkerApproval.PENDING:
            data['ui_url'] = None
        return data

    def get_has_token(self, obj) -> bool:
        """Return whether the worker has an active auth token."""
        if hasattr(obj, '_has_token'):
            return obj._has_token
        if not obj.user_id:
            return False
        from rest_framework.authtoken.models import Token
        return Token.objects.filter(user_id=obj.user_id).exists()


class WorkerAnswerSerializer(WorkerSerializer):
    """The worker as the heartbeat answers it: the row loaded at bind time, no joins.

    Leaves out ``accepted_by`` and ``disabled_by`` (usernames would cost a query
    per heartbeat), and ``software_version``, ``version_status`` and ``running_jobs`` (the answer goes to the
    worker, which does not need them).
    """

    class Meta(WorkerSerializer.Meta):
        fields = [
            name for name in WorkerSerializer.Meta.fields
            if name not in ('accepted_by', 'disabled_by', 'set_up_with_manager', 'benchmark_display',
                            'software_version', 'version_status', 'running_jobs')
        ]
        read_only_fields = [
            name for name in WorkerSerializer.Meta.read_only_fields if name != 'set_up_with_manager'
        ]
