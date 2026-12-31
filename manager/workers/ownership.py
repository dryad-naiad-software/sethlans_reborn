# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One scope for every owned object (UR-OW-2, UR-OW-3).

``OWNER_LOOKUP`` is the one table: model to the ORM path that reaches the
owning user.  ``visible_to(queryset, request)`` is the one rule:

* an admin sees everything;
* a worker agent sees what it sees today (its own permission classes and
  poll filters decide);
* a person sees the rows whose owner is that person;
* anyone else, an anonymous caller included, sees nothing.

A model missing from the table is empty for a person: a new model is closed
until it is listed here.  ``OwnedQuerysetMixin`` applies the rule in a
viewset's ``get_queryset``; ``OwnedRelatedField`` applies it to every row a
request body can name; ``OwnedFilterBackend`` applies it to every
foreign-key choice of a filter.  Another person's row is therefore missing,
exactly like one that does not exist (404 on a route, the same 400 in a body
or a filter).
"""

from django.core.exceptions import ImproperlyConfigured
from django_filters.filters import QuerySetRequestMixin
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import serializers

from . import roles
from .models import (
    Animation, AnimationFrame, AnimationVideo, Asset, ClientToken, Job, Project, RenderRecord, SequenceDiscovery,
    SequenceShot, SequenceSubmission, TiledJob, UnrealMeasurement,
)

OWNER_LOOKUP = {
    Project: 'owner',
    ClientToken: 'user',
    Asset: 'project__owner',
    Job: 'asset__project__owner',
    TiledJob: 'project__owner',
    Animation: 'project__owner',
    AnimationFrame: 'animation__project__owner',
    AnimationVideo: 'animation__project__owner',
    SequenceDiscovery: 'project__owner',
    SequenceSubmission: 'project__owner',
    SequenceShot: 'submission__project__owner',
    UnrealMeasurement: 'project__owner',
    RenderRecord: 'project__owner',
}


def is_worker_user(user) -> bool:
    """A worker agent's service user."""
    return hasattr(user, 'worker_profile')


def visible_to(queryset, request):
    """``queryset`` narrowed to what the caller of ``request`` may see.

    A call with no request is internal code (a service or a command) and is
    not narrowed; every request-driven path passes its request.
    """
    if request is None:
        return queryset
    user = getattr(request, 'user', None)
    if roles.is_admin(user) or is_worker_user(user):
        return queryset
    lookup = OWNER_LOOKUP.get(queryset.model)
    if lookup is None or not roles.is_person(user):
        return queryset.none()
    return queryset.filter(**{lookup: user})


def still_visible(model, pk, request):
    """Whether the row ``pk`` is still in the caller's scope: a plain read, never a lock.

    Called right after a row lock taken by the scoped pk (UR-OW-2): the owner may have changed
    between the scoped read and the lock.  The lock itself is never taken through the scope, whose
    joins would lock the Asset and Project rows and break the Project, then Job lock order.
    """
    return visible_to(model.objects.all(), request).filter(pk=pk).exists()


class OwnedQuerysetMixin:
    """``get_queryset`` of a viewset: its rows, scoped. Put before ``GenericAPIView`` in the bases."""

    def get_queryset(self):
        return visible_to(super().get_queryset(), getattr(self, 'request', None))


class OwnedRelatedField(serializers.PrimaryKeyRelatedField):
    """A primary-key field whose choices are only the rows the caller may see (UR-OW-3).

    A row of someone else is "does not exist", the answer for a pk that is not there.
    """

    def get_queryset(self):
        request = self.context.get('request')
        if request is None:
            raise ImproperlyConfigured(
                'OwnedRelatedField needs the request in the serializer context (pass get_serializer_context()).')
        return visible_to(super().get_queryset(), request)


def _scoped_choices(model):
    def choices(request):
        return visible_to(model.objects.all(), request)
    return choices


class OwnedFilterBackend(DjangoFilterBackend):
    """The django-filter backend with scoped foreign-key choices (UR-OW-3).

    Every filter that takes a ``queryset`` (``QuerySetRequestMixin``) takes its choices from ``visible_to``.  A
    person's filters also leave out ``assigned_worker``: it names machines.
    """

    PERSON_HIDDEN = ('assigned_worker',)

    def get_filterset(self, request, queryset, view):
        filterset = super().get_filterset(request, queryset, view)
        if filterset is None:
            return None
        user = getattr(request, 'user', None)
        if not (roles.is_admin(user) or is_worker_user(user)):
            for name in self.PERSON_HIDDEN:
                filterset.filters.pop(name, None)
        for flt in filterset.filters.values():
            if isinstance(flt, QuerySetRequestMixin):
                flt.queryset = _scoped_choices(flt.queryset.model)
        return filterset
