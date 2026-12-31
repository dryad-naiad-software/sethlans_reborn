# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# A tiled job can be canceled (#874).  Choices only, no change in the database.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0061_account_new_project_mode'),
    ]

    operations = [
        migrations.AlterField(
            model_name='tiledjob',
            name='status',
            field=models.CharField(
                choices=[('QUEUED', 'Queued'), ('RENDERING', 'Rendering'), ('ASSEMBLING', 'Assembling'),
                         ('DONE', 'Done'), ('ERROR', 'Error'), ('CANCELED', 'Canceled')],
                default='QUEUED', max_length=50,
            ),
        ),
    ]
