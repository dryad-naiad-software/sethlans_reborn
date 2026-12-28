# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fields of a job's assignment, kept out of ``serializers/jobs.py`` (size limit).

* :class:`PriorityField` (PR-2): a create body may carry ``priority``
  (0 Low, 1 Normal, 2 High, 3 Urgent), as a real JSON integer only; a user who is not an admin may
  send Low or Normal only (UR-DO-3).  The
  sequence submission create serializer uses it directly.
* :class:`PriorityFieldsMixin`: declares it and ignores it on an update
  (even an invalid value), so a PATCH of ``priority`` changes nothing; it
  changes only through the ``priority/`` action (PR-6).  Used by the
  animation and tiled job serializers.
* :class:`JobAssignmentFieldsMixin`: the same for ``JobSerializer``, plus
  the read-only ``queued_at``, ``retry_count`` and ``failed_on`` (RT-9, RT-11) and ``project_paused`` (PP-6);
  ``FIELD_NAMES`` is what ``JobSerializer.Meta.fields`` adds.
"""

from django.core.exceptions import ImproperlyConfigured
from drf_spectacular.utils import extend_schema_field
from rest_framework import serializers

from .. import roles
from ..constants import JobPriority, UnrealKind
from ..models import JobStatus
from ..models.job_failures import UNCOUNTED
from ..renderers.unreal_routing import is_worker_request
from .machine_facts import INTERNAL_CONTEXT

ADMIN_ONLY_PRIORITY = "Only an admin can set High or Urgent priority."

PRIORITY_HELP = (
    "Poll order, highest first: 0 Low, 1 Normal (default), 2 High, 3 Urgent. Settable on create "
    "only; it changes afterwards through the priority action."
)


class PriorityField(serializers.ChoiceField):
    """A ``JobPriority`` value given as a JSON integer (never a bool or a string)."""

    def __init__(self, **kwargs):
        kwargs.setdefault('required', False)
        kwargs.setdefault('help_text', PRIORITY_HELP)
        super().__init__(choices=JobPriority.choices, **kwargs)

    def to_internal_value(self, data):
        if isinstance(data, bool) or not isinstance(data, int):
            self.fail('invalid_choice', input=data)
        value = super().to_internal_value(data)
        request = self.context.get('request')
        if request is None and self.context.get(INTERNAL_CONTEXT) is not True:
            raise ImproperlyConfigured('PriorityField needs the request in the serializer context.')
        user = getattr(request, 'user', None)
        if value > JobPriority.NORMAL and roles.is_person(user) and not roles.is_admin(user):
            raise serializers.ValidationError(ADMIN_ONLY_PRIORITY)  # UR-DO-3: a user sends Low or Normal only
        return value


class PriorityFieldsMixin(serializers.Serializer):
    """Declares ``priority`` and drops it from an update's data (PR-2)."""

    priority = PriorityField()

    def to_internal_value(self, data):
        if self.instance is not None and hasattr(data, 'keys') and 'priority' in data:
            data = data.copy()
            data.pop('priority')
        return super().to_internal_value(data)

    def validate(self, attrs):
        if self.instance is not None:
            attrs.pop('priority', None)
        return super().validate(attrs)


class JobAssignmentFieldsMixin(PriorityFieldsMixin):
    """The job-assignment fields of ``JobSerializer`` (RT-9): ``priority``, the retry fields and ``project_paused`` (PP-6)."""

    FIELD_NAMES = ('priority', 'queued_at', 'retry_count', 'failed_on', 'project_paused')

    project_paused = serializers.BooleanField(
        source='asset.project.is_paused', read_only=True,
        help_text="Whether the job's project is paused (PP-6); the job waits whatever its own pause flag says.",
    )

    queued_at = serializers.DateTimeField(
        read_only=True,
        help_text="Poll order within a priority: when the job was made, or last re-queued after a failure.",
    )
    retry_count = serializers.SerializerMethodField(
        help_text="How many times the job failed on a machine and was queued again; 0 once it is in ERROR.",
    )
    failed_on = serializers.SerializerMethodField(
        help_text="The names of the workers the job failed on, oldest first, each once; null for a worker's own request.",
    )

    def get_retry_count(self, obj) -> int:
        """RT-9: the counted failure rows while the job is not ERROR (read from the page's prefetch).

        Never a refusal or a full card.
        """
        if obj.status == JobStatus.ERROR:
            return 0
        return sum(row.kind not in UNCOUNTED for row in obj.failures.all())

    @extend_schema_field(serializers.ListField(child=serializers.CharField(), allow_null=True))
    def get_failed_on(self, obj):
        """RT-9: the failed workers' names, oldest first; ``None`` for a worker token (it never needs them).

        A refused sound or shots job counts: that machine is out.  A render that was refused or filled the card is only a mark.
        """
        request = self.context.get('request')
        if request is not None and is_worker_request(request):
            return None
        rows = sorted(obj.failures.all(), key=lambda row: (row.failed_at, row.pk))
        return list(dict.fromkeys(row.worker_name for row in rows if not (
            row.kind in UNCOUNTED and obj.unreal_kind == UnrealKind.RENDER)))
