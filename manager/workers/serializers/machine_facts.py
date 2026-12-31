# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
No machine facts for a person who is not an admin (UR-OW-7).

Each mixin goes first in the bases of a serializer that carries machine facts.  After the normal
answer is built it nulls or empties those fields when the caller may not be told about machines
(``roles.sees_machines``: admins and worker agents see everything).  It fails closed: a serializer
with no request in its context raises ``ImproperlyConfigured`` unless the context says
``INTERNAL_CONTEXT`` (code that serializes for the manager itself).  Error texts are written without
names at their source, never filtered here.
"""

from django.core.exceptions import ImproperlyConfigured

from .. import roles
from ..constants_sequence import CARD_KIND_KEY


INTERNAL_CONTEXT = 'internal_machine_facts'


def request_hides_machines(request, context) -> bool:
    """Whether ``request``'s caller must not be told about machines; no request needs ``INTERNAL_CONTEXT``."""
    if request is None:
        if context.get(INTERNAL_CONTEXT) is True:
            return False
        raise ImproperlyConfigured(
            f"This serializer needs the request in its context (get_serializer_context()), or "
            f"{INTERNAL_CONTEXT}=True for the manager's own use.")
    return not roles.sees_machines(getattr(request, 'user', None))


def is_person_request(context) -> bool:
    """Whether the request in ``context`` is a caller who may not see machines; no request is not one.

    For code that only saves work (no machine query for a person); the mixins below decide, and fail closed.
    """
    request = context.get('request')
    return request is not None and not roles.sees_machines(getattr(request, 'user', None))


def hides_machines(context) -> bool:
    """Whether the answer built with serializer ``context`` must leave machine facts out."""
    return request_hides_machines(context.get('request'), context)


class _HideMixin:
    """Sets ``NULLED`` fields to ``None`` and ``EMPTIED`` fields to their empty value."""

    NULLED = ()
    EMPTIED = {}

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if hides_machines(self.context):
            for name in self.NULLED:
                if name in data:
                    data[name] = None
            for name, empty in self.EMPTIED.items():
                if name in data:
                    data[name] = empty
            self.hide_more(data)
        return data

    def hide_more(self, data):
        """Hook for a fact inside a larger field."""


class JobMachineFactsMixin(_HideMixin):
    """A job: the assigned machine, the machine lists, the last output and the card kind of a pilot."""

    NULLED = ('assigned_worker', 'assigned_worker_hostname', 'assigned_worker_name', 'unreal_machines',
              'unreal_machine_results', 'last_output', 'rendered_on', 'rendered_on_unknown')
    EMPTIED = {'failed_on': []}

    def hide_more(self, data):
        settings = data.get('render_settings')
        if isinstance(settings, dict) and CARD_KIND_KEY in settings:
            data['render_settings'] = {key: value for key, value in settings.items() if key != CARD_KIND_KEY}


class ShotMachineFactsMixin(_HideMixin):
    """A shot: its timings name the machine and the card."""

    NULLED = ('timings',)


class SubmissionMachineFactsMixin(_HideMixin):
    """A version's detail: the machine list of its piece key."""

    NULLED = ('machines',)


class ProjectMachineFactsMixin(_HideMixin):
    """A project's measurement summary keeps its counts and loses the machine list of each key."""

    def hide_more(self, data):
        summary = data.get('unreal_measurement')
        if isinstance(summary, dict) and 'keys' in summary:
            data['unreal_measurement'] = {**summary, 'keys': None}
