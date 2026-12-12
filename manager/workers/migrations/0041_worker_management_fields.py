# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Worker management WM-ST-1, step 1 of 3: every new Worker column, nullable or
# with its default, and the Notification model.  ``approval`` defaults to
# ``accepted`` here (every existing row was enrolled before approval existed);
# 0043 sets the default to ``pending``.  0042 fills uuid, name,
# name_key and first_seen; 0043 adds the constraints.

import django.db.models.deletion
import django.utils.timezone
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0040_client_kind_unreal'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        migrations.AddField(
            model_name='worker',
            name='uuid',
            field=models.UUIDField(editable=False, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='name',
            field=models.CharField(max_length=63, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='name_key',
            field=models.CharField(editable=False, max_length=63, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='set_up_with_manager',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.AddField(
            model_name='worker',
            name='name_request_seq',
            field=models.PositiveBigIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name='worker',
            name='approval',
            field=models.CharField(
                choices=[('pending', 'Waiting for approval'), ('accepted', 'Accepted')],
                default='accepted', max_length=10,
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='accepted_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='accepted_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='+', to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='disabled_at',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='disabled_by',
            field=models.ForeignKey(
                blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                related_name='+', to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='offline_since',
            field=models.DateTimeField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='machine_id_hash',
            field=models.CharField(
                blank=True, editable=False, max_length=64, null=True, unique=True,
                help_text="Lowercase hex SHA-256 of the worker's machine id; never '' and never serialized.",
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='enroll_ip',
            field=models.GenericIPAddressField(blank=True, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='first_ip',
            field=models.GenericIPAddressField(blank=True, editable=False, null=True),
        ),
        migrations.AddField(
            model_name='worker',
            name='hold',
            field=models.CharField(
                blank=True, null=True, max_length=20,
                choices=[('paused', 'Paused'), ('outside_hours', 'Outside its hours'), ('in_use', 'In use')],
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='first_seen',
            field=models.DateTimeField(default=django.utils.timezone.now, editable=False),
        ),
        migrations.CreateModel(
            name='Notification',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[
                    ('worker_offline', 'Worker went offline'), ('worker_online', 'Worker is back online'),
                    ('worker_pending', 'Worker waiting for approval'), ('worker_renamed', 'Worker renamed itself'),
                ], max_length=20)),
                ('message', models.TextField(help_text="Fixed text with the worker's name; kept for email later.")),
                ('worker_name', models.CharField(blank=True, default='', max_length=63)),
                ('previous_name', models.CharField(
                    blank=True, help_text='The old name, for a worker_renamed alert.', max_length=63, null=True)),
                ('link', models.CharField(
                    blank=True, default='', help_text="A server-built web-app path starting with one '/'.",
                    max_length=255)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('acknowledged_at', models.DateTimeField(blank=True, db_index=True, null=True)),
                ('worker', models.ForeignKey(
                    blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                    related_name='notifications', to='workers.worker')),
            ],
        ),
    ]
