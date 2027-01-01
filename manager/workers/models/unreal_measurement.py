# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
One record per Unreal pilot attempt (Unreal foundation FR-PM-1).

A record is keyed by ``(asset, overrides_sha256, target_sha256)``: the
asset (which carries the archive pins), the project's CVar-override hash
when the pilot was created, and the hash of the target (engine build,
map, sequence, preset).  Its results stay null until the pilot's worker
reports them through ``POST /api/jobs/{id}/pilot-result/``.

Invariant: ``project_id == asset.project_id`` (an Unreal asset cannot
move to another project, FR-MR-11).  Rows are created only by
``services/unreal_pilot.py`` and their results written only by the
``pilot-result/`` action; no serializer writes them.  The state of a
record and of a key is derived (``renderers/unreal_measured.py``).

Per-machine memory test (FR-MT-R-1): a record belongs to one worker
and one card kind.  Exactly one record per (key, worker, card kind) is
``current``; the flag is moved under the locks when a new record of
the pair is created (no partial unique constraint: MySQL drops those).
Records made before migration 0032 stay as history, never current.

Smart pilot (UP-6, UP-12): ``verdict_source='reference'`` marks a result
derived from another machine's ``reference`` record of the same key; it is
usable only while that record is current, ``fits`` and not stale
(``services/machine_reference.valid_q``).
"""

from django.db import models
from django.utils import timezone

from ..constants import UNREAL_GAME_OVERRIDES_CHOICES, UNREAL_TEXTURE_STREAMING_CHOICES


class MeasurementVerdict(models.TextChoices):
    """A result's verdict; '' while testing or after a failed test."""

    NONE = '', 'None'
    FITS = 'fits', 'Fits'
    DOES_NOT_FIT = 'does_not_fit', 'Does not fit'


# The one home of these values (UP-12); everything else imports them.
SOURCE_REFERENCE = 'reference'
STALE_DRIVER_CHANGED, STALE_NO_SPILL_CHECK, STALE_JOB_FAILED = 'driver_changed', 'no_spill_check', 'job_failed'
# The first test does not fit: the pair is tested once more, with texture streaming on (#732).
STALE_TRY_STREAMING = 'try_streaming'
VERDICT_SOURCE_CHOICES = (('', ''), ('pilot', 'pilot'), ('spill', 'spill'), ('job_peak', 'job_peak'),
                          ('covered', 'covered'), (SOURCE_REFERENCE, SOURCE_REFERENCE))
STALE_REASON_CHOICES = (('', ''), (STALE_DRIVER_CHANGED, STALE_DRIVER_CHANGED),
                        (STALE_NO_SPILL_CHECK, STALE_NO_SPILL_CHECK), (STALE_JOB_FAILED, STALE_JOB_FAILED),
                        (STALE_TRY_STREAMING, STALE_TRY_STREAMING))


class UnrealMeasurement(models.Model):
    """A pilot render's measurement of a project target's peak GPU memory."""

    project = models.ForeignKey(
        'workers.Project', on_delete=models.CASCADE, related_name='unreal_measurements',
    )
    asset = models.ForeignKey(
        'workers.Asset', on_delete=models.CASCADE, related_name='unreal_measurements',
    )
    overrides_sha256 = models.CharField(max_length=64)
    target_sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(default=timezone.now)
    pilot_job = models.OneToOneField(
        'workers.Job', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='unreal_measurement',
    )
    engine_build = models.CharField(max_length=32)
    map = models.CharField(max_length=512)
    sequence = models.CharField(max_length=512)
    preset = models.CharField(max_length=512)
    remeasure = models.BooleanField(
        default=False, help_text="Created by an admin re-measurement of a measured key.",
    )
    # Results: all null until a successful pilot-result report.
    peak_mb = models.IntegerField(null=True, blank=True)
    peak_source = models.CharField(max_length=8, blank=True, default='')
    # What the pilot ran with, from its preset (gpu-memory-reader FR-GC-7).
    # Information only: never part of the key (FR-GC-9); '' until measured,
    # and on records measured before migration 0026.
    game_overrides = models.CharField(
        max_length=16, blank=True, default='', choices=UNREAL_GAME_OVERRIDES_CHOICES,
    )
    texture_streaming = models.CharField(
        max_length=16, blank=True, default='', choices=UNREAL_TEXTURE_STREAMING_CHOICES,
    )
    card_delta_peak_mb = models.IntegerField(null=True, blank=True)
    baseline_used_mb = models.IntegerField(null=True, blank=True)
    baseline_drift_mb = models.IntegerField(null=True, blank=True)
    peak_phase = models.CharField(max_length=8, blank=True, default='')
    max_sample_gap_s = models.FloatField(null=True, blank=True)
    prep_s = models.FloatField(null=True, blank=True)
    warmup_s = models.FloatField(null=True, blank=True)
    warmup_ran = models.BooleanField(null=True, blank=True)
    render_s = models.FloatField(null=True, blank=True)
    frames = models.IntegerField(null=True, blank=True)
    seconds_per_frame = models.FloatField(null=True, blank=True)
    per_shot = models.JSONField(null=True, blank=True)
    worker = models.ForeignKey(
        'workers.Worker', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='unreal_measurements',
    )
    worker_hostname = models.CharField(max_length=255, blank=True, default='')
    gpu_index = models.IntegerField(null=True, blank=True)
    gpu_name = models.CharField(max_length=128, blank=True, default='')
    gpu_total_mb = models.IntegerField(null=True, blank=True)
    csv_local_used_peak_mb = models.IntegerField(null=True, blank=True)
    # The pilot's RAM figures (per-card spec FR-PC-MGR-1, FR-PC-RAM-3): null
    # until measured, on older records, and when the worker had any figure
    # unknown.  No CHECK constraints (SQLite re-validates old rows on ADD COLUMN).
    ram = models.JSONField(null=True, blank=True)
    ram_process_commit_peak_mb = models.IntegerField(null=True, blank=True)
    shared_machine = models.BooleanField(null=True, blank=True)
    measured_at = models.DateTimeField(null=True, blank=True)
    # Per-machine result (FR-MT-R-1).
    card_kind = models.CharField(max_length=32, blank=True, default='')
    driver_version = models.CharField(max_length=64, blank=True, default='')
    verdict = models.CharField(max_length=16, blank=True, default='', choices=MeasurementVerdict.choices)
    verdict_source = models.CharField(max_length=16, blank=True, default='', choices=VERDICT_SOURCE_CHOICES)
    stale_reason = models.CharField(max_length=16, blank=True, default='', choices=STALE_REASON_CHOICES)
    current = models.BooleanField(default=False)
    covered_by = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='covers',
    )
    # UP-6: the record a ``reference`` result was derived from (read-side validity, UP-7).
    reference = models.ForeignKey(
        'self', on_delete=models.SET_NULL, null=True, blank=True, related_name='+',
    )
    base_target_sha256 = models.CharField(max_length=64, blank=True, default='')
    measured_ranges = models.JSONField(null=True, blank=True)
    # The key's shots and how many of them the test saw (#841); null without shots and on older records.
    shots_total = models.IntegerField(null=True, blank=True)
    shots_tested = models.IntegerField(null=True, blank=True)
    shared_peak_mb = models.IntegerField(null=True, blank=True)
    job_peak_max_mb = models.IntegerField(null=True, blank=True)
    lower_bound_mb = models.IntegerField(null=True, blank=True)
    # The pair's second test, asked to render with texture streaming on (#732); what it really ran with
    # is ``texture_streaming``.  Set when the record is made, never changed.
    streaming_forced = models.BooleanField(default=False)
    # The reserve the worker added to a second test's peak, part of ``peak_mb`` (0: none).
    streaming_reserve_mb = models.IntegerField(default=0)

    def __str__(self):
        return f"UnrealMeasurement {self.pk} (asset {self.asset_id})"

    class Meta:
        ordering = ['-created_at', '-id']
        indexes = [
            models.Index(
                fields=['asset', 'overrides_sha256', 'target_sha256', '-created_at', '-id'],
                name='unrealmeas_key_latest_idx',
            ),
            models.Index(
                fields=['asset', 'overrides_sha256', 'target_sha256', 'worker', 'card_kind', 'current'],
                name='unrealmeas_pair_idx',
            ),
        ]
