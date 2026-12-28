# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The failure kind ``card_full`` (#788): a render filled the graphics card's memory.  Choices only, no change in the
# database.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0059_unreal_shot_system_and_refusal'),
    ]

    operations = [
        migrations.AlterField(
            model_name='jobfailure',
            name='kind',
            field=models.CharField(
                choices=[('machine', 'Machine'), ('project', 'Project'), ('refused', 'Refused'),
                         ('card_full', 'Graphics card full')],
                default='machine', max_length=16,
            ),
        ),
    ]
