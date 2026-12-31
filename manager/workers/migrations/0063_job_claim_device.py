# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Which graphics card or processor a job was claimed for (#881).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0062_tiled_job_canceled'),
    ]

    operations = [
        migrations.AddField(
            model_name='job',
            name='claim_device',
            field=models.JSONField(
                blank=True, editable=False, null=True,
                help_text='The device the worker reserved for its last claim: kind and cards; null when it did not say.',
            ),
        ),
    ]
