# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The render history (#885).  It starts empty: the tries of older jobs are not known.

import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0063_job_claim_device'),
    ]

    operations = [
        migrations.CreateModel(
            name='RenderRecord',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('project_name', models.CharField(max_length=40)),
                ('claim_generation', models.PositiveIntegerField(help_text='Which claim of the job this try was.')),
                ('render_name', models.CharField(
                    help_text='The animation, tiled image, version or single job.', max_length=200
                )),
                ('piece_kind', models.CharField(
                    choices=[
                        ('image', 'Image'), ('frame', 'Frame'), ('tile', 'Tile'),
                        ('frame_tile', 'Tile of a frame'), ('shots', 'Shots'),
                    ],
                    max_length=12
                )),
                ('frame', models.IntegerField(help_text='Null for the shots of a sequence.', null=True)),
                ('tile_row', models.PositiveIntegerField(
                    help_text='Counted from 0, as in the name of the job.', null=True
                )),
                ('tile_column', models.PositiveIntegerField(null=True)),
                ('first_shot', models.PositiveIntegerField(help_text='Counted from 1, as in the version.', null=True)),
                ('last_shot', models.PositiveIntegerField(null=True)),
                ('part_of_shot', models.BooleanField(
                    default=False, help_text='The job was only a part of its one shot.'
                )),
                ('worker_name', models.CharField(blank=True, default='', max_length=63)),
                ('renderer', models.CharField(
                    choices=[('BLENDER', 'Blender'), ('UNREAL', 'Unreal Engine')], max_length=16
                )),
                ('render_engine', models.CharField(blank=True, default='', max_length=50)),
                ('device', models.JSONField(help_text="As in the job's claim_device.", null=True)),
                ('started_at', models.DateTimeField()),
                ('ended_at', models.DateTimeField()),
                ('seconds', models.IntegerField(
                    help_text='The render time the worker reported; null when it did not.', null=True
                )),
                ('result', models.CharField(
                    choices=[
                        ('done', 'Done'), ('failed', 'Failed'), ('handed_back', 'Handed back'), ('canceled', 'Canceled'),
                    ],
                    max_length=12
                )),
                ('job', models.ForeignKey(
                    db_constraint=False, db_index=False, null=True,
                    on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='workers.job'
                )),
                ('project', models.ForeignKey(
                    db_constraint=False, db_index=False, null=True,
                    on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='workers.project'
                )),
                ('worker', models.ForeignKey(
                    db_constraint=False, db_index=False, null=True,
                    on_delete=django.db.models.deletion.DO_NOTHING, related_name='+', to='workers.worker'
                )),
            ],
            options={
                'indexes': [
                    models.Index(fields=['ended_at', 'id'], name='renderrecord_ended_idx'),
                    models.Index(fields=['project', 'ended_at', 'id'], name='renderrecord_project_idx'),
                    models.Index(fields=['worker', 'ended_at', 'id'], name='renderrecord_worker_idx'),
                ],
                'constraints': [
                    models.UniqueConstraint(
                        fields=('job', 'claim_generation', 'started_at'), name='renderrecord_one_per_claim'),
                ],
            },
        ),
    ]
