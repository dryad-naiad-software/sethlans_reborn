# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Taken names (UR-OW-5): a project name is unique per owner, an asset name per project.

The serializers check the name themselves and DRF's generated validators
are off, so the answer is always the same 400 under ``name`` with the text
the old farm-wide rule gave ("project with this name already exists.").
The database constraint still decides a race: its ``IntegrityError`` becomes
the same 400 (:func:`raise_if_name_taken`).
"""
from rest_framework import serializers


def taken_text(model) -> str:
    """The text DRF's unique validator gave: ``<model> with this name already exists.``"""
    return f"{model._meta.verbose_name} with this name already exists."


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
