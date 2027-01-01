# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# How many of a sequence's shots a memory test saw (#841).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0066_asset_card_hold'),
    ]

    operations = [
        migrations.AddField(
            model_name='unrealmeasurement',
            name='shots_total',
            field=models.IntegerField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='unrealmeasurement',
            name='shots_tested',
            field=models.IntegerField(blank=True, null=True),
        ),
    ]
