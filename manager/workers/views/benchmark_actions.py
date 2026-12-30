# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker's benchmark report: ``POST /api/heartbeat/benchmark/`` (BM-9, BM-12, BM-13).

A worker token only (``IsWorker``), JSON only.  A list-level action, so it
never meets the ``{uuid}`` detail routes.  The shape is checked here; the
device, identity, backend and epoch against the caller's own locked Worker
row in ``services/benchmarks.store_report``.  The worker has already
scaled a CPU's seconds to a card's samples: nothing is scaled here.
"""

import logging
import re

from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import extend_schema, inline_serializer
from rest_framework import serializers, status
from rest_framework.decorators import action
from rest_framework.response import Response

from sethlans_manager.parsers import FiniteJSONParser

from ..models import BenchmarkStatus
from ..permissions import IsWorker
from ..serializers.worker_card_schemas import DetailResponse
from ..services import benchmarks
from .token_actions import ADMIN_ONLY
from .worker_lookup import worker_not_found, worker_pk_for

logger = logging.getLogger(__name__)

MIN_SECONDS = 0.05
MAX_SECONDS = 3600
_VERSION = re.compile(r'\A\d+\.\d+\.\d+\Z')
_SIGNATURE = re.compile(r'\A[0-9a-f]{64}\Z')


class BenchmarkReportSerializer(serializers.Serializer):
    """The body of one benchmark report (BM-9); OpenAPI and shape checks."""

    device_key = serializers.CharField(
        max_length=64, trim_whitespace=False, help_text="'cpu' or a card key of the caller's report.")
    identity = serializers.CharField(
        max_length=255, trim_whitespace=False, help_text="The card identity, or the CPU name.")
    settings_sig = serializers.RegexField(
        _SIGNATURE, max_length=64, help_text="The compute settings signature of the run's start.")
    backend = serializers.CharField(max_length=16, help_text="'CPU', or the card's backend.")
    status = serializers.ChoiceField(choices=BenchmarkStatus.choices)
    seconds = serializers.FloatField(
        required=False, allow_null=True, min_value=MIN_SECONDS, max_value=MAX_SECONDS,
        help_text="Frame time in seconds, a CPU's scaled to a card's samples; null when failed.",
    )
    threads = serializers.IntegerField(required=False, allow_null=True, min_value=1, max_value=1024)
    blender_version = serializers.RegexField(_VERSION, max_length=16)
    error = serializers.CharField(required=False, allow_blank=True, max_length=500, default='')
    epoch = serializers.IntegerField(min_value=0, help_text="The benchmark_epoch of the answer the run started from.")

    def validate(self, attrs):
        done = attrs['status'] == BenchmarkStatus.DONE
        seconds = attrs.get('seconds')
        if done and seconds is None:
            raise serializers.ValidationError({'seconds': "A done report needs seconds."})
        if not done and seconds is not None:
            raise serializers.ValidationError({'seconds': "A failed report has no seconds."})
        cpu = attrs['device_key'] == 'cpu'
        has_threads = attrs.get('threads') is not None
        if has_threads and not cpu:
            raise serializers.ValidationError({'threads': "Only the cpu device has threads."})
        if cpu and not has_threads:
            raise serializers.ValidationError({'threads': "The cpu device needs its thread count."})
        attrs['seconds'] = seconds
        attrs['threads'] = attrs.get('threads')
        if done:
            attrs['error'] = ''
        return attrs


_StoredResponse = inline_serializer('BenchmarkStored', {'stored': serializers.BooleanField()})
_StaleResponse = inline_serializer('BenchmarkStale', {'error': serializers.CharField()})
_RerunResponse = inline_serializer('BenchmarkRerun', {'benchmark_epoch': serializers.IntegerField()})


class WorkerBenchmarkActionsMixin:
    """Mixin providing the benchmark report and Run again actions for WorkerHeartbeatViewSet."""

    @extend_schema(
        tags=['Worker Agent'], request=BenchmarkReportSerializer,
        responses={200: _StoredResponse, 400: OpenApiTypes.OBJECT, 409: _StaleResponse},
    )
    @action(
        detail=False, methods=['post'], url_path='benchmark',
        permission_classes=[IsWorker], parser_classes=[FiniteJSONParser],
    )
    def benchmark(self, request):
        """Store the caller's benchmark result of one device (BM-9)."""
        body = BenchmarkReportSerializer(data=request.data)
        body.is_valid(raise_exception=True)
        worker = request.user.worker_profile
        try:
            benchmarks.store_report(worker.pk, body.validated_data)
        except benchmarks.ReportRefused as refusal:
            if refusal.stale:
                return Response({"error": benchmarks.STALE_EPOCH}, status=status.HTTP_409_CONFLICT)
            logger.warning("Refused a benchmark report from worker id=%s: %s", worker.pk, refusal.message)
            return Response({"error": refusal.message}, status=status.HTTP_400_BAD_REQUEST)
        return Response({"stored": True}, status=status.HTTP_200_OK)

    @extend_schema(
        tags=['Management UI'], request=None,
        responses={200: _RerunResponse, 401: DetailResponse, 403: DetailResponse, 404: DetailResponse},
    )
    @action(detail=True, methods=['post'], url_path='rerun-benchmarks', permission_classes=ADMIN_ONLY)
    def rerun_benchmarks(self, request, uuid=None):
        """Run again (BM-15): every device of the worker is benchmarked anew on its next pass."""
        pk = worker_pk_for(uuid)
        epoch = benchmarks.rerun_benchmarks(pk) if pk is not None else None
        if epoch is None:
            return worker_not_found()
        logger.info("Worker id=%s benchmarks run again by user id=%s", pk, request.user.pk)
        return Response({"benchmark_epoch": epoch}, status=status.HTTP_200_OK)
