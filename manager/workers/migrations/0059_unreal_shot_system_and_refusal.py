# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The frames of one shot come from one operating system (#751): the split shot a piece belongs to and the system
# that claimed it, when a worker was last ready for Unreal, plus the failure kind ``refused``.  No data step: a piece
# queued before stays open to every system.

from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0058_unreal_streaming_second_test'),
    ]

    operations = [
        migrations.AddField(
            model_name='job',
            name='unreal_split_shot',
            field=models.PositiveIntegerField(
                blank=True, editable=False, null=True,
                help_text="Unreal pieces of a shot cut into several pieces: the shot's index while its pieces belong to "
                          "one operating system; null for any other job and once the shot is open to every system.",
            ),
        ),
        migrations.AddField(
            model_name='job',
            name='unreal_system',
            field=models.CharField(
                blank=True, default='', editable=False, max_length=8,
                help_text="Unreal jobs: the operating system of the worker that claimed it last ('windows', 'linux').",
            ),
        ),
        migrations.AddField(
            model_name='worker',
            name='unreal_ready_at',
            field=models.DateTimeField(blank=True, editable=False, null=True),
        ),
        migrations.AlterField(
            model_name='jobfailure',
            name='kind',
            field=models.CharField(
                choices=[('machine', 'Machine'), ('project', 'Project'), ('refused', 'Refused')],
                default='machine', max_length=16,
            ),
        ),
        migrations.AddIndex(
            model_name='job',
            index=models.Index(
                fields=['unreal_split_shot', 'sequence_submission', 'status', 'unreal_system'],
                name='job_split_shot_idx',
            ),
        ),
    ]
