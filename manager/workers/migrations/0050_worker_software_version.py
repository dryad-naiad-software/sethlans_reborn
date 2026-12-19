# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Adds the version a worker reports in its heartbeat.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0049_plain_help_text'),
    ]

    operations = [
        migrations.AddField(
            model_name='worker',
            name='software_version',
            field=models.CharField(
                blank=True, default='', max_length=32,
                help_text="Sethlans version the worker reported in its heartbeat, '' when unknown. Self-reported.",
            ),
        ),
    ]
