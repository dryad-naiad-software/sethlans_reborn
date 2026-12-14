# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Fields of a job's assignment, kept out of ``serializers/jobs.py`` (size limit).

* :class:`PriorityField` (PR-2): a create body may carry ``priority``
  (0 Low, 1 Normal, 2 High, 3 Urgent), as a real JSON integer only.  The
  sequence submission create serializer uses it directly.
* :class:`PriorityFieldsMixin`: declares it and ignores it on an update
  (even an invalid value), so a PATCH of ``priority`` changes nothing; it
  changes only through the ``priority/`` action (PR-6).  Used by the
  animation and tiled job serializers.
* :class:`JobAssignmentFieldsMixin`: the same for ``JobSerializer``, whose
  new job copies its animation's priority (PR-3); ``FIELD_NAMES`` is what
  ``JobSerializer.Meta.fields`` adds.
"""

from rest_framework import serializers

from ..constants import JobPriority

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
        return super().to_internal_value(data)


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
    """The job-assignment fields of ``JobSerializer`` (RT-9): for now ``priority`` only."""

    FIELD_NAMES = ('priority',)

    def validate(self, attrs):
        attrs = super().validate(attrs)
        animation = attrs.get('animation')
        if self.instance is None and animation is not None:
            attrs['priority'] = animation.priority  # children match their parent (PR-3)
        return attrs
