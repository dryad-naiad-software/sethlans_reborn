# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What a person (not an admin) may do through ``JobViewSet`` (UR-DO-1, UR-OW-2).

* ``create`` takes only the name, scene, priority and render settings; any other key is 400.
* Unreal work (UR-DO-4): without the tick, a create on an Unreal asset and the requeue and unpause of an
  Unreal job are 403 ``unreal_not_allowed``.  A person, with the tick too, sends Unreal work through
  ``sequence-submissions/`` only: ``jobs/`` takes Blender work from a person (the smaller safe choice; an
  admin still creates an Unreal job here).
* ``visible_pk`` gives the pk of the URL's job from the scoped ``get_object``; the actions that lock
  the row by pk (cancel, requeue, pause, unpause) call it first.
* ``recheck_visible`` is the plain read right after that lock: the job may have changed owner
  between the scoped read and the lock, and then it answers as a missing row.
"""

from django.http import Http404
from rest_framework.exceptions import ValidationError

from .. import roles
from ..client_token_kinds import CREATE_KEYS
from ..models import Asset, ClientKind, Job
from ..ownership import still_visible, visible_to
from ..strict_json import unknown_keys
from ..unreal_gate import is_unreal, require_unreal, require_unreal_for

# A person's create takes the name, scene, priority and render settings, nothing the manager or a worker fills in.
PERSON_JOB_KEYS = CREATE_KEYS[ClientKind.BLENDER]['job'] | {'priority'}


class JobPersonRulesMixin:
    """Create keys and the scoped lock steps of ``JobViewSet``."""

    def create(self, request, *args, **kwargs):
        """A person (not an admin) sends only ``PERSON_JOB_KEYS``: any other key is 400 (UR-DO-1)."""
        unknown = [] if roles.is_admin(request.user) else unknown_keys(request.data, PERSON_JOB_KEYS)
        if unknown:
            raise ValidationError({'detail': f"Unknown keys: {', '.join(unknown)}."})
        if not roles.is_admin(request.user) and is_unreal(self._asset_renderer(request)):
            require_unreal(request)
            raise ValidationError({'asset_id': ["Send Unreal work with a sequence submission."]})
        return super().create(request, *args, **kwargs)

    @staticmethod
    def _asset_renderer(request):
        """The renderer of the project of the asset the body names, among the caller's own; ``None`` when none."""
        try:
            pk = int(request.data.get('asset_id'))
        except (AttributeError, TypeError, ValueError):
            return None
        return visible_to(Asset.objects.all(), request).filter(pk=pk).values_list('project__renderer', flat=True).first()

    def require_unreal_job(self, job):
        """The Unreal tick for a requeue or an unpause of an Unreal job (UR-DO-4); call under the row lock."""
        require_unreal_for(self.request, job.renderer)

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
