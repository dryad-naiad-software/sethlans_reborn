# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Body and answer of ``POST /api/jobs/{id}/memory-report/`` (Unreal
per-machine memory test, FR-MT-S-3).

Strict JSON, every key but the last required (``null`` where allowed):

* ``measurement_id`` -- the result the job's gate used (positive int);
* ``card_kind`` -- the card kind of the card the job ran on;
* ``card_key`` -- that card's key ``pci:dddd:bb:dd.f``;
* ``driver_version`` -- null or ``[0-9A-Za-z.\\-]{1,40}``; UE's ``Unknown`` is null;
* ``spilled`` -- true, false or null (no reading, Linux);
* ``spill_cause`` -- ``self`` or ``contention``; null exactly when ``spilled`` is not true;
* ``shared_peak_mb`` -- null or ``0..MAX_PEAK_MB``;
* ``job_peak_mb`` -- null or ``1..MAX_PEAK_MB``;
* ``render_launched`` -- true or false (UP-9): a render launch of the job started.  A report sent after
  the warm-up only has it false and null spill figures; a ``null`` ``spilled`` after a render launch
  means the machine could not check for spill;
* ``streaming_possible`` -- true or false, never null (#787): a second memory test with texture streaming
  on could help this render.  Optional: without it, it is not known, and no such test follows.

The answer is ``{"result": <pair state>}`` with the state names
(``unreal_machine.PAIR_STATES``, ``MachineStateEnum``; ``SpillCauseEnum``
for the cause, both pinned in ``drf_config``).
"""

from rest_framework import serializers

from shared.unreal.vram_gate import MAX_PEAK_MB

from ..card_keys import is_pci_card_key
from ..renderers.unreal_machine import PAIR_STATES
from .machine_report_fields import CardKindField, DriverVersionField
from .strict_fields import StrictBooleanField, StrictCharField, StrictIntegerField

SPILL_SELF, SPILL_CONTENTION = 'self', 'contention'
SPILL_CAUSES = (SPILL_SELF, SPILL_CONTENTION)
MAX_RECORD_ID = 2 ** 63 - 1  # a BigAutoField primary key


class MemoryReportRequestSerializer(serializers.Serializer):
    """Body of ``POST /api/jobs/{id}/memory-report/`` (job-independent rules only)."""

    measurement_id = StrictIntegerField(
        min_value=1, max_value=MAX_RECORD_ID, help_text="The memory result the job's gate used.")
    card_kind = CardKindField()
    card_key = StrictCharField(max_length=20, help_text="The key of the card the job ran on, pci:dddd:bb:dd.f.")
    driver_version = DriverVersionField()
    spilled = StrictBooleanField(
        allow_null=True, help_text="The job spilled into shared memory; null when not measurable.")
    spill_cause = serializers.ChoiceField(
        choices=SPILL_CAUSES, allow_null=True, help_text="self or contention; null unless spilled is true.")
    shared_peak_mb = StrictIntegerField(
        min_value=0, max_value=MAX_PEAK_MB, allow_null=True,
        help_text="Largest shared GPU memory of the job's processes on its card.")
    job_peak_mb = StrictIntegerField(
        min_value=1, max_value=MAX_PEAK_MB, allow_null=True, help_text="The job's own peak GPU memory.")
    render_launched = StrictBooleanField(
        help_text="A render launch of the job started (UP-9); false for a report sent after the warm-up only, "
                  "which has no spill figure.")
    streaming_possible = StrictBooleanField(
        required=False, help_text="A second memory test with texture streaming on could help this render; not known "
                                  "when it is missing.")

    def validate_card_key(self, value):
        if not is_pci_card_key(value):
            raise serializers.ValidationError("Must be a card key pci:dddd:bb:dd.f.")
        return value

    def validate(self, attrs):
        if not attrs['render_launched'] and (
                attrs['spilled'] is not None or attrs['spill_cause'] is not None or attrs['shared_peak_mb'] is not None):
            raise serializers.ValidationError(
                {'render_launched': ["Must be true when the report has a spill figure."]})
        if (attrs['spilled'] is True) != (attrs['spill_cause'] is not None):
            raise serializers.ValidationError(
                {'spill_cause': ["Must be set exactly when spilled is true."]})
        return attrs


class MemoryReportResponseSerializer(serializers.Serializer):
    result = serializers.ChoiceField(
        choices=PAIR_STATES, help_text="The state of the pair (machine, card kind) for the job's key.")
