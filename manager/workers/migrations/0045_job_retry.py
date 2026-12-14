# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Retry on another machine (RT-2, RT-11): the failure record, ``Job.queued_at``
# (copied from ``submitted_at`` for existing rows) and the poll-order index,
# which makes the old ``(status, is_paused)`` index redundant.

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


def copy_submitted_at(apps, schema_editor):
    job = apps.get_model('workers', 'Job')
    job.objects.using(schema_editor.connection.alias).update(queued_at=models.F('submitted_at'))


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0044_job_priority'),
    ]

    operations = [
        migrations.CreateModel(
            name='JobFailure',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('worker_name', models.CharField(help_text="The worker's name when the job failed on it.", max_length=63)),
                ('kind', models.CharField(choices=[('machine', 'Machine'), ('project', 'Project')],
                                          default='machine', max_length=16)),
                ('error', models.TextField(blank=True, default='', help_text='The first 1,000 characters of the error.')),
                ('failed_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('job', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='failures',
                                          to='workers.job', db_index=False)),
                ('worker', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                             related_name='job_failures', to='workers.worker')),
            ],
        ),
        migrations.AddIndex(
            model_name='jobfailure',
            index=models.Index(fields=['job', 'worker'], name='jobfailure_job_worker_idx'),
        ),
        migrations.AddField(
            model_name='job',
            name='queued_at',
            field=models.DateTimeField(
                default=django.utils.timezone.now,
                help_text='Poll order within a priority: when the job was made, or last re-queued after a failure (RT-11).'),
        ),
        migrations.RunPython(copy_submitted_at, migrations.RunPython.noop),
        migrations.AddIndex(
            model_name='job',
            index=models.Index(fields=['status', 'is_paused', '-priority', 'queued_at', 'id'], name='job_poll_order_idx'),
        ),
        migrations.RemoveIndex(
            model_name='job',
            name='workers_job_status_c3d401_idx',
        ),
    ]
