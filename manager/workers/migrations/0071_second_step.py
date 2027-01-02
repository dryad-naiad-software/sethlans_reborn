# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
# The second step at sign-in (codes of an authenticator app): its tables, the account's session mark and its alert.

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


def _id():
    return models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')


def _user(related_name, field=models.ForeignKey):
    return field(on_delete=django.db.models.deletion.CASCADE, related_name=related_name, to=settings.AUTH_USER_MODEL)


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0070_manager_alerts'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='account',
            name='session_mark',
            field=models.CharField(
                blank=True, db_default='', default='', max_length=16,
                help_text="Changes when the second step is turned on, replaced or turned off; "
                          "a session with another mark is over."),
        ),
        migrations.AlterField(
            model_name='notification',
            name='kind',
            field=models.CharField(
                choices=[
                    ('worker_offline', 'Worker went offline'), ('worker_online', 'Worker is back online'),
                    ('worker_pending', 'Worker waiting for approval'), ('worker_renamed', 'Worker renamed itself'),
                    ('user_pending', 'Account waiting for approval'), ('disk_low', 'Disk nearly full'),
                    ('certificate_changed', 'Certificate replaced'),
                    ('sign_in_guessing', 'Many wrong codes at sign-in'),
                ], max_length=20),
        ),
        migrations.CreateModel(
            name='SecondStep',
            fields=[
                ('id', _id()),
                ('secret', models.CharField(
                    help_text="The secret of the phone, encrypted for this user.", max_length=255)),
                ('last_used_step', models.BigIntegerField(
                    help_text="The 30-second step of the last code used; a code works once.")),
                ('turned_on_at', models.DateTimeField()),
                ('user', _user('second_step', models.OneToOneField)),
            ],
        ),
        migrations.CreateModel(
            name='BackupCode',
            fields=[
                ('id', _id()),
                ('code_hash', models.CharField(max_length=64)),
                ('used_at', models.DateTimeField(blank=True, null=True)),
                ('user', _user('backup_codes')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('user', 'code_hash'), name='workers_backup_code_unique')],
            },
        ),
        migrations.CreateModel(
            name='KnownComputer',
            fields=[
                ('id', _id()),
                ('token_hash', models.CharField(max_length=64, unique=True)),
                ('mark', models.CharField(
                    help_text="The account's session mark when the computer was remembered.", max_length=16)),
                ('password_state', models.CharField(
                    help_text="The user's session hash then; another password makes the row void.", max_length=64)),
                ('browser', models.CharField(help_text="A plain browser name for the list.", max_length=60)),
                ('created_at', models.DateTimeField()),
                ('last_used_at', models.DateTimeField()),
                ('user', _user('known_computers')),
            ],
        ),
    ]
