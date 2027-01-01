# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The last log lines a machine sent when an admin asked for them (#895).

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0067_measurement_shots_tested'),
    ]

    operations = [
        migrations.AddField(
            model_name='worker',
            name='can_send_log',
            field=models.BooleanField(default=False, editable=False),
        ),
        migrations.CreateModel(
            name='WorkerLog',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('request_id', models.UUIDField(
                    help_text='The request that waits for its answer; null once it came.', null=True
                )),
                ('requested_at', models.DateTimeField(help_text='Of the last request, answered or not.', null=True)),
                ('requested_by', models.PositiveBigIntegerField(
                    help_text='The id of the user who asked last. No foreign key: the user may be gone.', null=True
                )),
                ('received_at', models.DateTimeField(help_text='Null while there is no copy.', null=True)),
                ('cut', models.BooleanField(default=False, help_text='Whether the machine left out older lines.')),
                ('lines', models.JSONField(default=list, help_text='Masked, oldest first; see shared/log_lines.py.')),
                ('worker', models.OneToOneField(
                    on_delete=django.db.models.deletion.CASCADE, related_name='log_copy', to='workers.worker'
                )),
            ],
        ),
    ]
