# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Blender benchmark (BM-12, BM-15, BM-19): the per-device result table and the worker's settings
# signature and run-again epoch.

import django.db.models.deletion
import django.utils.timezone
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0046_project_pause'),
    ]

    operations = [
        migrations.AddField(
            model_name='worker',
            name='benchmark_epoch',
            field=models.PositiveIntegerField(default=0, editable=False),
        ),
        migrations.AddField(
            model_name='worker',
            name='benchmark_settings_sig',
            field=models.CharField(blank=True, default='', editable=False, max_length=64),
        ),
        migrations.CreateModel(
            name='DeviceBenchmark',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('device_key', models.CharField(max_length=64)),
                ('identity', models.CharField(help_text='The card kind, or the CPU name, the run measured.', max_length=255)),
                ('settings_sig', models.CharField(
                    help_text="The worker's compute settings signature at the run.", max_length=64)),
                ('backend', models.CharField(help_text="CPU, or the card's Cycles backend. Recorded only.", max_length=16)),
                ('status', models.CharField(choices=[('done', 'Done'), ('failed', 'Failed')], max_length=8)),
                ('seconds', models.FloatField(
                    blank=True, help_text="Frame time in seconds, a CPU's scaled to a card's samples.", null=True)),
                ('threads', models.PositiveSmallIntegerField(
                    blank=True, help_text='CPU threads of the run (cpu only).', null=True)),
                ('blender_version', models.CharField(max_length=16)),
                ('error', models.CharField(blank=True, default='', max_length=500)),
                ('measured_at', models.DateTimeField(default=django.utils.timezone.now)),
                ('worker', models.ForeignKey(
                    on_delete=django.db.models.deletion.CASCADE, related_name='benchmarks', to='workers.worker')),
            ],
            options={
                'constraints': [
                    models.UniqueConstraint(fields=('worker', 'device_key'), name='devicebenchmark_worker_device_uniq'),
                    models.CheckConstraint(
                        condition=models.Q(models.Q(('seconds__isnull', False), ('status', 'done')),
                                           models.Q(('seconds__isnull', True), ('status', 'failed')), _connector='OR'),
                        name='devicebenchmark_seconds_by_status'),
                ],
            },
        ),
    ]
