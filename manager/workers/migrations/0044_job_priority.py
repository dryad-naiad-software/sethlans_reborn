# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Job priorities (PR-2): Low, Normal, High or Urgent on a job, an animation,
# a tiled job and a sequence version; existing rows are Normal.

from django.db import migrations, models


def _priority():
    return models.PositiveSmallIntegerField(
        choices=[(0, 'Low'), (1, 'Normal'), (2, 'High'), (3, 'Urgent')], db_default=1, default=1,
        help_text='Poll order, highest first; changed through the priority action.',
    )


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0043_worker_management_constraints'),
    ]

    operations = [
        migrations.AddField(model_name=name, name='priority', field=_priority())
        for name in ('animation', 'job', 'sequencesubmission', 'tiledjob')
    ]
