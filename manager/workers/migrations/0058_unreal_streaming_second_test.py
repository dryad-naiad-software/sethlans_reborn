# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The second Unreal memory test with texture streaming on (#732): the record's own flag and reserve, and the
# stale reason ``try_streaming``.  No data step: a result stored before stays as it is until it is measured again.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0057_job_name_length'),
    ]

    operations = [
        migrations.AddField(
            model_name='unrealmeasurement',
            name='streaming_forced',
            field=models.BooleanField(default=False),
        ),
        migrations.AddField(
            model_name='unrealmeasurement',
            name='streaming_reserve_mb',
            field=models.IntegerField(default=0),
        ),
        migrations.AlterField(
            model_name='unrealmeasurement',
            name='stale_reason',
            field=models.CharField(
                blank=True,
                choices=[
                    ('', ''), ('driver_changed', 'driver_changed'), ('no_spill_check', 'no_spill_check'),
                    ('job_failed', 'job_failed'), ('try_streaming', 'try_streaming'),
                ],
                default='', max_length=16,
            ),
        ),
    ]
