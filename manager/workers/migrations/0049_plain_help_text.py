# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Only changes the help text of two Job fields.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0048_unreal_smart_pilot'),
    ]

    operations = [
        migrations.AlterField(
            model_name='job',
            name='sequence_submission',
            field=models.ForeignKey(blank=True, help_text='Unreal sequence pieces and audio jobs: their submission.', null=True, on_delete=django.db.models.deletion.CASCADE, related_name='jobs', to='workers.sequencesubmission'),
        ),
        migrations.AlterField(
            model_name='job',
            name='target_worker',
            field=models.ForeignKey(blank=True, help_text='Unreal pilots: the only worker that may claim this memory test.', null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='targeted_jobs', to='workers.worker'),
        ),
    ]
