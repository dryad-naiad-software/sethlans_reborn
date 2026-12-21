# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a person (not an admin) may do through ``JobViewSet`` (UR-DO-1, UR-OW-2).

* ``create`` takes only the name, scene, priority and render settings; any other key is 400.
* ``visible_pk`` gives the pk of the URL's job from the scoped ``get_object``; the actions that lock
  the row by pk (cancel, requeue, pause, unpause) call it first.
* ``recheck_visible`` is the plain read right after that lock: the job may have changed owner
  between the scoped read and the lock, and then it answers as a missing row.
"""

from django.http import Http404
from rest_framework.exceptions import ValidationError

from .. import roles
from ..client_token_kinds import CREATE_KEYS
from ..models import ClientKind, Job
from ..ownership import still_visible
from ..strict_json import unknown_keys

# A person's create takes the name, scene, priority and render settings, nothing the manager or a worker fills in.
PERSON_JOB_KEYS = CREATE_KEYS[ClientKind.BLENDER]['job'] | {'priority'}


class JobPersonRulesMixin:
    """Create keys and the scoped lock steps of ``JobViewSet``."""

    def create(self, request, *args, **kwargs):
        """A person (not an admin) sends only ``PERSON_JOB_KEYS``: any other key is 400 (UR-DO-1)."""
        unknown = [] if roles.is_admin(request.user) else unknown_keys(request.data, PERSON_JOB_KEYS)
        if unknown:
            raise ValidationError({'detail': f"Unknown keys: {', '.join(unknown)}."})
        return super().create(request, *args, **kwargs)

    def visible_pk(self):
        """The pk of the URL's job from the scoped ``get_object`` (UR-OW-2); ``Job.DoesNotExist`` when not visible."""
        try:
            return self.get_object().pk
        except Http404:
            raise Job.DoesNotExist from None

    def recheck_visible(self, job):
        """Right after the row lock: ``Job.DoesNotExist`` when the job left the caller's scope meanwhile."""
        if not still_visible(Job, job.pk, self.request):
            raise Job.DoesNotExist
