# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Values that are fixed once the child jobs were made (#646).

The jobs of an animation or a tiled job copy the parent's values on create and
are not made again, and the assembly reads the parent's values together with
them. An update may send such a value back unchanged, never another one; the
same holds for a child job's copies (#655). A parent's update writes only what
is left, on the locked row (#652).
"""

from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import NotFound

from ..parent_status import lock_parent
from .name_checks import raise_if_name_taken


class FixedValuesMixin(serializers.Serializer):
    """Refuse another value for the fields in ``fixed_after_creation`` on an update.

    Values are compared after the field's own conversion (related rows by id,
    dictionaries by content). An unchanged value is dropped, never written
    back: ``100.0`` equals a stored ``100``, but the assembly takes only an int.
    """

    #: Names of serializer fields.
    fixed_after_creation: tuple = ()
    fixed_message: str = ''

    def values_are_fixed(self) -> bool:
        """Whether the updated row ``self.instance`` keeps the listed values."""
        return True

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        if self.instance is None or not self.values_are_fixed():
            return values
        errors = {}
        for name in self.fixed_after_creation:
            source = self.fields[name].source
            if source in values and values.pop(source) != getattr(self.instance, source):
                errors[name] = [self.fixed_message]
        if errors:
            raise serializers.ValidationError(errors)
        return values


class FixedAfterCreationMixin(FixedValuesMixin):
    """An animation or tiled job: fixed values, and an update of the locked row.

    ``validate()`` must not run the create rules on an update.
    """

    def update(self, instance, validated_data):
        """Write only the sent values, on the locked row, and return that row (#652).

        Tile results and the assembly write the row while a request runs;
        saving the copy read at its start would undo them.
        """
        model = type(instance)
        try:
            with transaction.atomic():
                row = lock_parent(model, instance.pk)
                if row is None:
                    raise NotFound()
                for field, value in validated_data.items():
                    setattr(row, field, value)
                row.save(update_fields=sorted(validated_data))  # nothing sent: nothing is written
        except IntegrityError as exc:  # the name was taken after the unique check
            raise_if_name_taken(exc, model, model.objects.filter(
                project_id=instance.project_id, name=validated_data.get('name')).exclude(pk=instance.pk))
        return row
