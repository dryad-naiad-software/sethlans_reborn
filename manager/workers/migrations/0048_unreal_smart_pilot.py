# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Unreal smart pilot (UP-12): reference-derived results (``reference``, ``verdict_source`` of 16 characters)
# and the stale reasons ``no_spill_check`` and ``job_failed``.  No data step.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0047_device_benchmarks'),
    ]

    operations = [
        migrations.AddField(
            model_name='unrealmeasurement',
            name='reference',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
                to='workers.unrealmeasurement',
            ),
        ),
        migrations.AlterField(
            model_name='unrealmeasurement',
            name='stale_reason',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', ''), ('driver_changed', 'driver_changed'), ('no_spill_check', 'no_spill_check'),
                    ('job_failed', 'job_failed'),
                ],
                default='', max_length=16,
            ),
        ),
        migrations.AlterField(
            model_name='unrealmeasurement',
            name='verdict_source',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', ''), ('pilot', 'pilot'), ('spill', 'spill'), ('job_peak', 'job_peak'),
                    ('covered', 'covered'), ('reference', 'reference'),
                ],
                default='', max_length=16,
            ),
        ),
    ]
