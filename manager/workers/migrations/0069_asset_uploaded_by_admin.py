# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Whether an admin uploaded a scene. Existing rows do not know it: False, so their jobs keep the scene checks.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0068_worker_log'),
    ]

    operations = [
        migrations.AddField(
            model_name='asset',
            name='uploaded_by_admin',
            field=models.BooleanField(
                db_default=False, default=False, editable=False,
                help_text='Whether an admin uploaded this scene file. '
                          'False when unknown, and once its project moved to another owner.',
            ),
        ),
    ]
