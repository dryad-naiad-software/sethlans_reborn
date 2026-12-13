# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Worker management WM-ST-1, step 3 of 3: uuid unique and non-null, name and
# name_key non-null with name_key unique, hostname no longer unique, the
# default approval of a new row is ``pending``, and the name ordering.

import uuid

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0042_worker_management_fill'),
    ]

    operations = [
        migrations.AlterField(
            model_name='worker',
            name='uuid',
            field=models.UUIDField(default=uuid.uuid4, editable=False, unique=True),
        ),
        migrations.AlterField(
            model_name='worker',
            name='name',
            field=models.CharField(max_length=63),
        ),
        migrations.AlterField(
            model_name='worker',
            name='name_key',
            field=models.CharField(editable=False, max_length=63, unique=True),
        ),
        migrations.AlterField(
            model_name='worker',
            name='hostname',
            field=models.CharField(max_length=255),
        ),
        migrations.AlterField(
            model_name='worker',
            name='approval',
            field=models.CharField(
                choices=[('pending', 'Waiting for approval'), ('accepted', 'Accepted')],
                default='pending', max_length=10,
            ),
        ),
        migrations.AlterModelOptions(
            name='worker',
            options={'ordering': ['name_key']},
        ),
    ]
