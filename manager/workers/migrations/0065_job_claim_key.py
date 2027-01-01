# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The key that tells a claim sent twice from a second claim (#898).

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0064_render_record'),
    ]

    operations = [
        migrations.AddField(
            model_name='job',
            name='claim_key',
            field=models.CharField(
                blank=True, db_default='', default='', editable=False, max_length=32,
                help_text='The key the worker made for its last claim; the same claim sent again is confirmed by it.',
            ),
        ),
    ]
