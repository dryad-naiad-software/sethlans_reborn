# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Users and roles (UR-MG-6): the sign-up and scene limit settings.


import django.core.validators
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0053_name_unique_per_owner'),
    ]

    operations = [
        migrations.AddField(
            model_name='managersettings',
            name='signup_enabled',
            field=models.BooleanField(
                db_default=False, default=False,
                help_text='People may ask for an account on the sign-up page (UR-MG-6). Off on a new install.',
            ),
        ),
        migrations.AddField(
            model_name='managersettings',
            name='signup_needs_approval',
            field=models.BooleanField(
                db_default=True, default=True,
                help_text='A new sign-up waits for an admin; off lets people straight in (UR-MG-6).',
            ),
        ),
        migrations.AddField(
            model_name='managersettings',
            name='user_scene_limit_gb',
            field=models.PositiveIntegerField(
                blank=True,
                help_text='The total size of scenes a user may have uploaded, in GB; blank for no limit (UR-MG-6).',
                null=True,
                validators=[django.core.validators.MinValueValidator(1), django.core.validators.MaxValueValidator(1000000)],
            ),
        ),
    ]
