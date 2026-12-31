# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The output a job's last try left: in the job itself, and as an answer of its own (#889)."""

from rest_framework import serializers

from shared.log_masking import mask

from ..constants import Renderer
from ..renderers.unreal_routing import is_worker_request

LAST_OUTPUT_HELP = (
    "The end of what the renderer wrote in the last finished try, up to 64 KB, with account names, secrets and share "
    "hosts masked. Not in lists, nor in what a worker reads: see last-output/. Null for people who are not admins."
)


def leaves_output_out(context) -> bool:
    """Whether an answer goes without ``last_output``: a list, or the job a worker asks for every other second."""
    view = context.get('view')
    if view is None or getattr(view, 'swagger_fake_view', False):
        return False
    action = getattr(view, 'action', None)
    if action == 'list':
        return True
    request = context.get('request')
    return action == 'retrieve' and request is not None and is_worker_request(request)


class LastOutputFieldMixin:
    """``last_output`` of ``JobSerializer``: left out where nobody needs it, masked wherever it is read."""

    def get_fields(self):
        fields = super().get_fields()
        if leaves_output_out(self.context):
            fields.pop('last_output', None)
        return fields

    def to_representation(self, instance):
        data = super().to_representation(instance)
        if data.get('last_output'):
            data['last_output'] = mask(data['last_output'])
        return data


class JobLastOutputSerializer(serializers.Serializer):
    """``GET jobs/{id}/last-output/``."""

    renderer = serializers.ChoiceField(
        choices=Renderer.choices,
        help_text="BLENDER: the end of Blender's output, then of its error output. UNREAL: a summary of the render; "
                  "the full log is only on the machine.")
    machine = serializers.CharField(allow_null=True, help_text="The machine it comes from; null when it is not known.")
    attempt = serializers.IntegerField(
        allow_null=True, help_text="Which try it comes from, counted from 1; null when the machine gave the job back "
                                   "without a try, or when it is not known.")
    cut = serializers.BooleanField(help_text="Whether the beginning was left out.")
    text = serializers.CharField(allow_blank=True, help_text="Plain text; '' when nothing was stored.")
