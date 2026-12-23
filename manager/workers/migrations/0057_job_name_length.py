# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
# #643: Job.name gets room for the built names of tile and frame jobs.

import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0056_job_claim_generation'),
    ]

    operations = [
        migrations.AlterField(
            model_name='job',
            name='name',
            field=models.CharField(
                help_text='A unique name for the render job within its asset.', max_length=100,
                validators=[django.core.validators.MinLengthValidator(4)],
            ),
        ),
    ]
