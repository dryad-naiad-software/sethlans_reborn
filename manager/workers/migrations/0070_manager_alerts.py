# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
# The alerts for a nearly full disk and a replaced certificate, and what the manager keeps to raise each once (#932).

from django.db import migrations, models


def _kept(length, text):
    return models.CharField(blank=True, db_default='', default='', editable=False, help_text=text, max_length=length)


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0069_asset_uploaded_by_admin'),
    ]

    operations = [
        migrations.AddField(
            model_name='managersettings',
            name='alerted_certificate',
            field=_kept(64, "Fingerprint the last certificate alert was about, '' when none (#932)."),
        ),
        migrations.AddField(
            model_name='managersettings',
            name='known_certificate',
            field=_kept(
                64, "Fingerprint of the manager's certificate the farm trusts, '' before the first start (#932)."),
        ),
        migrations.AddField(
            model_name='managersettings',
            name='low_disk_areas',
            field=_kept(
                100, "What lies on the disks that are nearly full, comma-separated; '' when none (#932)."),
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
                ], max_length=20),
        ),
    ]
