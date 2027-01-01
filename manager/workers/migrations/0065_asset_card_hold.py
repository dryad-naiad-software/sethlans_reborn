# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The hold of a version that stops graphics cards, and the failure kind it counts (#785); no data."""

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0064_render_record'),
    ]

    operations = [
        migrations.AddField(
            model_name='asset',
            name='card_hold_lifted_at',
            field=models.DateTimeField(
                blank=True, null=True,
                help_text='When an admin last let this version go on; older card faults do not count.'),
        ),
        migrations.AddField(
            model_name='asset',
            name='card_hold_since',
            field=models.DateTimeField(
                blank=True, null=True,
                help_text='Since when no more jobs of this version are given out, because it stopped graphics cards.'),
        ),
        migrations.AlterField(
            model_name='jobfailure',
            name='kind',
            field=models.CharField(
                choices=[
                    ('machine', 'Machine'), ('project', 'Project'), ('refused', 'Refused'),
                    ('card_full', 'Graphics card full'), ('card_fault', 'Graphics card stopped answering'),
                ],
                default='machine', max_length=16),
        ),
    ]
