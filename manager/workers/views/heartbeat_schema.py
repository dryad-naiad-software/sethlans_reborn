# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
OpenAPI schema serializers for the worker heartbeat endpoint.

Extracted from ``heartbeat.py`` to keep that module under the 300-line
cap and to give drf-spectacular a concrete shape to introspect for the
heartbeat response (issue #131).

These serializers are documentation-only — they are referenced from
``@extend_schema(responses=...)`` on ``WorkerHeartbeatViewSet.create``
and never instantiated against runtime data.  The actual response is
still assembled as a plain dict in ``_process_heartbeat``; if a new
field is added to that response, mirror it here so it appears in
``/api/schema/``.
"""

from drf_spectacular.utils import inline_serializer
from rest_framework import serializers

from ..constants_worker import WorkerNameRequestResult
from ..models import BenchmarkStatus
from ..serializers import WorkerAnswerSerializer
from ..serializers.worker_card_schemas import CardChoiceRequestField


# Item shape for ``required_blender_versions`` — each entry advertises
# both the major series (e.g. ``"4.2"``) and the resolved patch version
# (e.g. ``"4.2.3"``).  Workers use this to decide which Blender builds
# to download/install.
_RequiredBlenderVersionItem = inline_serializer(
    name="RequiredBlenderVersion",
    fields={
        "series": serializers.CharField(
            help_text="Major Blender series, e.g. '4.2'.",
        ),
        "version": serializers.CharField(
            help_text="Resolved patch version, e.g. '4.2.3'.",
        ),
    },
)


# Item shape for ``benchmarks``: the worker's stored rows, as the worker matches them against its devices.
_BenchmarkItem = inline_serializer(
    name="WorkerBenchmarkRow",
    fields={
        "device_key": serializers.CharField(help_text="'cpu' or a card key."),
        "identity": serializers.CharField(help_text="The card kind, or the CPU name, the run measured."),
        "settings_sig": serializers.CharField(help_text="The compute settings signature of the run."),
        "status": serializers.ChoiceField(choices=BenchmarkStatus.choices),
    },
)


class WorkerNameRequestResultSerializer(serializers.Serializer):
    """The answer to a worker's name request (WM-NM-6); OpenAPI only."""

    seq = serializers.IntegerField(help_text="The seq of the request this answers.")
    result = serializers.ChoiceField(choices=WorkerNameRequestResult.choices)
    name_request_seq = serializers.IntegerField(
        required=False,
        help_text="The row's applied seq; only on a stale result.",
    )


class LogRequestSerializer(serializers.Serializer):
    """An admin's request for the worker's log (#895); OpenAPI only."""

    id = serializers.UUIDField(help_text="Goes back with the lines, once.")
    user_id = serializers.IntegerField(help_text="Who asked first; the worker names it in its own log.")


class WorkerHeartbeatResponseSerializer(WorkerAnswerSerializer):
    """Documents the heartbeat response envelope for OpenAPI.

    Inherits every field on :class:`WorkerAnswerSerializer` (the row without
    the ``accepted_by`` and ``disabled_by`` usernames) and adds the
    fields injected by ``_process_heartbeat`` after the base
    ``WorkerSerializer`` payload is produced.

    .. note::

       The response never carries an API token, on either branch.  The
       worker obtains its token from ``POST /api/enroll/`` and already
       holds it when it calls this endpoint (issue #215 removed the
       former ``token`` field from the full-registration response).
    """

    required_blender_versions = serializers.ListField(
        child=_RequiredBlenderVersionItem,
        help_text=(
            "Blender series/versions the manager wants every worker to "
            "have installed.  Workers compare this list against their "
            "local installations and download missing builds.  Absent "
            "while the worker is waiting for approval."
        ),
        required=False,
    )
    benchmarks = serializers.ListField(
        child=_BenchmarkItem,
        help_text=(
            "The worker's stored benchmark rows (BM-14).  The worker matches them against its live "
            "devices to decide which are due.  Absent while the worker is waiting for approval."
        ),
        required=False,
    )
    benchmark_epoch = serializers.IntegerField(
        help_text=(
            "The count a \"Run again\" raises (BM-15); a benchmark report carries the value of the answer "
            "its run started from.  Absent while the worker is waiting for approval."
        ),
        required=False,
    )
    dismissed_card_alerts = serializers.ListField(
        child=serializers.CharField(),
        help_text=(
            "Ids of card alerts an admin dismissed (worker card selection "
            "FR-CR-4).  The worker removes these alerts; an unknown id is "
            "ignored.  Taken only from this authenticated answer."
        ),
    )

    # Inherited from WorkerSerializer (so not re-added to ``fields``); in
    # this answer it is the value after the heartbeat's outcome was
    # processed (FR-CM-12).
    card_choice_request = CardChoiceRequestField(
        help_text=(
            "The pending graphics card change for this worker (worker card "
            "selection FR-CM-12), null when none.  Carried in every answer "
            "until the worker reports its outcome or an admin withdraws it."
        ),
    )

    # Only on the heartbeat answer, never on ``WorkerSerializer`` (WM-ST-5).
    name_request_result = WorkerNameRequestResultSerializer(
        required=False, allow_null=True,
        help_text=(
            "The answer to the worker's name request (WM-NM-6); absent when "
            "the heartbeat carried none."
        ),
    )

    log_request = LogRequestSerializer(
        required=False,
        help_text=(
            "An admin asks for the worker's newest log lines; the worker answers with ``POST heartbeat/log/``. "
            "In every answer while the request is open, absent otherwise."
        ),
    )

    class Meta(WorkerAnswerSerializer.Meta):
        # Re-declare fields so the new entries appear in the schema in
        # addition to every WorkerAnswerSerializer field.  We don't mutate
        # WorkerSerializer.Meta.fields — that would alter the base
        # serializer's output for every other consumer.
        fields = list(WorkerAnswerSerializer.Meta.fields) + [
            "required_blender_versions",
            "benchmarks",
            "benchmark_epoch",
            "dismissed_card_alerts",
            "name_request_result",
            "log_request",
        ]
