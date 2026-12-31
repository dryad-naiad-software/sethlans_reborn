# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Name rules: how long a typed job name may be, and taken names.

A job name a person or client types stays within 40 characters; the column
is wider for the child jobs' built names (:class:`TypedJobNameLength`).

Taken names (UR-OW-5, #879): a project name is unique per owner; the name of an asset, an animation and a
tiled job per project; a job name per asset.  The database compares names, in the checks as in the
constraints, so upper and lower case differ where its constraint says so.

The serializers check the name themselves and DRF's generated validators
are off, so the answer is always the same 400 under ``name`` with the text
the old farm-wide rule gave ("project with this name already exists.").
The database constraint still decides a race: its ``IntegrityError`` becomes
the same 400 (:func:`raise_if_name_taken`).
"""
from django.db import IntegrityError, transaction
from rest_framework import serializers

from ..constants_names import JOB_NAME_TYPED_LENGTH
from ..models import Job
from ..services.id_slices import id_slices


class TypedJobNameLength:
    """Refuse a name over 40 characters, unless an update sends the job's own name back (#643)."""

    requires_context = True

    def __call__(self, value, field):
        instance = field.parent.instance
        if len(value) <= JOB_NAME_TYPED_LENGTH or (instance is not None and value == instance.name):
            return
        message = serializers.CharField.default_error_messages['max_length']
        raise serializers.ValidationError(message.format(max_length=JOB_NAME_TYPED_LENGTH), code='max_length')


def taken_text(model) -> str:
    """The text DRF's unique validator gave: ``<model> with this name already exists.``"""
    label = 'job' if model is Job else model._meta.verbose_name
    return f"{label} with this name already exists."


def taken_error(model) -> serializers.ValidationError:
    """The 400 body of a taken name."""
    return serializers.ValidationError({'name': [taken_text(model)]})


def check_name_free(model, queryset, instance=None, *, field_level=False) -> None:
    """Raise the taken-name 400 when ``queryset`` (the rows with this owner or project and name) has a row.

    ``field_level`` is for a ``validate_name`` method: DRF files its error under ``name`` itself.
    """
    if instance is not None:
        queryset = queryset.exclude(pk=instance.pk)
    if queryset.exists():
        if field_level:
            raise serializers.ValidationError(taken_text(model))
        raise taken_error(model)


def raise_if_name_taken(exc, model, queryset):
    """After an ``IntegrityError``: the taken-name 400 when the name is now taken, else the error itself."""
    if queryset.exists():
        raise taken_error(model) from exc
    raise exc


class UniqueNameMixin(serializers.Serializer):
    """The name of a render is unique in its project, or a job's in its scene: a taken one is the 400 (#879).

    ``Meta.validators`` must be empty: DRF's own check of the constraint names no field.
    """

    #: The foreign key the name is unique within.
    name_scope: str = 'project'

    def validate(self, data):
        scope = data.get(self.name_scope) or getattr(self.instance, self.name_scope, None)
        name = data.get('name', getattr(self.instance, 'name', None))
        if 'name' in data or (self.instance is not None and self.name_scope in data):
            model = self.Meta.model
            check_name_free(model, model.objects.filter(**{self.name_scope: scope, 'name': name}), self.instance)
        return super().validate(data)

    def create(self, validated_data):
        """Insert the row; a name taken after the check is the same 400."""
        try:
            if transaction.get_connection().in_atomic_block:  # a savepoint keeps the caller's transaction usable
                with transaction.atomic():
                    return super().create(validated_data)
            return super().create(validated_data)  # a single Blender job: no transaction is opened (FR-PM-8)
        except IntegrityError as exc:
            model = self.Meta.model
            raise_if_name_taken(exc, model, model.objects.filter(
                **{self.name_scope: validated_data[self.name_scope], 'name': validated_data['name']}))


def insert_child_jobs(asset, jobs):
    """Insert the frame or tile jobs of a new render of ``asset`` (#879).

    Their names are built from the render's.  Another job of the scene may have one of them: a single job
    named like a frame, or the frames of an animation that was renamed since.

    Raises:
        ValidationError: such a job exists; the 400 is under ``name``, the field that can be changed.
    """
    try:
        with transaction.atomic():
            Job.objects.bulk_create(jobs)
    except IntegrityError as exc:
        for names in id_slices([job.name for job in jobs]):
            taken = Job.objects.filter(asset=asset, name__in=names).order_by('pk').values_list('name', flat=True).first()
            if taken is not None:
                raise serializers.ValidationError({'name': [
                    f"This name would give a new job the name '{taken}', which another job of the scene already has. "
                    "Choose another name."]}) from exc
        raise
