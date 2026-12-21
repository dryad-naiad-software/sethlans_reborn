# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Users and roles (UR-AC-1, UR-OW-1): the Account table and a nullable project owner.
# The data fill is the next migration (a data fill cannot share a file with table changes
# on PostgreSQL and MySQL); the unique rules change in the one after.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('workers', '0050_worker_software_version'),
    ]

    operations = [
        migrations.CreateModel(
            name='Account',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('username_key', models.CharField(
                    help_text='The username in lower case; it decides which names are taken.',
                    max_length=150, unique=True)),
                ('approval', models.CharField(
                    choices=[('approved', 'Approved'), ('pending', 'Pending')], default='approved',
                    help_text="A pending account's user is not active until an admin approves it.", max_length=16)),
                ('may_send_unreal', models.BooleanField(
                    default=False, help_text='An admin lets this user send Unreal work.')),
                ('must_change_password', models.BooleanField(
                    default=False,
                    help_text='Set when an admin made or reset the account; cleared by the own-password change.')),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('approved_at', models.DateTimeField(blank=True, null=True)),
                ('approved_by', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL, related_name='+',
                    to=settings.AUTH_USER_MODEL)),
                ('user', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, related_name='account',
                    to=settings.AUTH_USER_MODEL)),
            ],
        ),
        migrations.AddField(
            model_name='project',
            name='owner',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='projects',
                help_text='The user the project belongs to; no owner means only admins see it (UR-OW-1).',
                to=settings.AUTH_USER_MODEL),
        ),
    ]
