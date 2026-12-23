# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Values that are fixed once the child jobs were made (#646).

The jobs of an animation or a tiled job copy the parent's values on create and
are not made again, and the assembly reads the parent's values together with
them. An update may send such a value back unchanged, never another one.
"""

from rest_framework import serializers


class FixedAfterCreationMixin(serializers.Serializer):
    """Refuse another value for the fields in ``fixed_after_creation`` on an update.

    Values are compared after the field's own conversion (related rows by id,
    dictionaries by content). An unchanged value is dropped, never written
    back: ``100.0`` equals a stored ``100``, but the assembly takes only an
    int. ``validate()`` must not run the create rules on an update.
    """

    #: Names of serializer fields.
    fixed_after_creation: tuple = ()
    fixed_message: str = ''

    def to_internal_value(self, data):
        values = super().to_internal_value(data)
        if self.instance is None:
            return values
        errors = {}
        for name in self.fixed_after_creation:
            source = self.fields[name].source
            if source in values and values.pop(source) != getattr(self.instance, source):
                errors[name] = [self.fixed_message]
        if errors:
            raise serializers.ValidationError(errors)
        return values
