# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The page a person's new projects start on (#870): every existing account keeps the guided one.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0060_job_failure_card_full'),
    ]

    operations = [
        migrations.AddField(
            model_name='account',
            name='new_project_mode',
            field=models.CharField(
                choices=[('guided', 'Guided'), ('advanced', 'Advanced')], default='guided',
                help_text='The page a new project starts on; the user chooses it.', max_length=16,
            ),
        ),
    ]
