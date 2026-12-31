# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The graphics card or processor of a job, for admins (#881)."""

from rest_framework import serializers

from ..constants_worker import DeviceUnknown
from ..renderers.unreal_routing import is_worker_request
from ..services.claim_device import rendered_on

FIELD_NAMES = ('rendered_on', 'rendered_on_unknown')


class RenderedOnFields(serializers.Serializer):
    """The two fields, as a job and a piece of a render show them."""

    rendered_on = serializers.CharField(
        read_only=True, allow_null=True,
        help_text="The graphics card or cards its last try was claimed for, also when that try failed before the "
                  "renderer started: for example '2 x Radeon RX 7900 XT', or 'Processor'. Null before it starts, when "
                  "it cannot be said (see 'rendered_on_unknown'), and for users who are not admins. A job shown to a "
                  "worker has neither field.")
    rendered_on_unknown = serializers.ChoiceField(
        choices=DeviceUnknown.choices, read_only=True, allow_null=True,
        help_text="Why a started one has no 'rendered_on': 'not_known' (Eevee and Workbench do not follow the chosen "
                  "card, or the machine never named the card) or 'not_recorded' (the machine did not say).")


class JobRenderedOnMixin(RenderedOnFields):
    """Adds the fields to a job; a worker's own requests never carry them.

    ``Job`` has no attribute of these names: the fields give null and are filled here, both from one reading.
    """

    def to_representation(self, instance):
        data = super().to_representation(instance)
        request = self.context.get('request')
        if request is not None and is_worker_request(request):
            for name in FIELD_NAMES:
                data.pop(name, None)
            return data
        data.update(zip(FIELD_NAMES, rendered_on(
            instance.status, instance.started_at, instance.renderer, instance.render_engine, instance.claim_device)))
        return data
