# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Users and roles (UR-AC-1): every existing project goes to the lowest-pk active admin that is
# a person, and every person gets an Account (approved). A person is a user with a usable
# password that is no worker's service user, unless a non-staff user whose name starts with ``worker_``.
# Data only, in its own file: it cannot share one with table changes on PostgreSQL and MySQL.

from django.conf import settings
from django.db import migrations
from django.db.models import Exists, OuterRef

KEY_LENGTH = 150
BATCH = 500


def _keys(users):
    """``{pk: username_key}``: the lower-case name, or ``<name>~<pk>`` when another user already took it.

    ``~`` is outside the characters a new username may hold, so a made-up key never clashes with a real one.
    """
    taken = set()
    keys = {}
    for pk, username in users:
        key = username.lower()[:KEY_LENGTH]
        if key in taken:
            suffix = f'~{pk}'
            key = key[:KEY_LENGTH - len(suffix)] + suffix
        taken.add(key)
        keys[pk] = key
    return keys


def fill(apps, schema_editor):
    app_label, model_name = settings.AUTH_USER_MODEL.split('.')
    User = apps.get_model(app_label, model_name)
    Worker = apps.get_model('workers', 'Worker')
    Project = apps.get_model('workers', 'Project')
    Account = apps.get_model('workers', 'Account')
    people = (
        User.objects.exclude(Exists(Worker.objects.filter(user_id=OuterRef('pk'))))
        .exclude(password__startswith='!')  # Django's unusable-password marker
        .exclude(is_staff=False, username__istartswith='worker_')
        .order_by('pk')
    )
    admin = people.filter(is_staff=True, is_active=True).first()
    if admin is not None:
        Project.objects.filter(owner__isnull=True).update(owner=admin)
    existing = set(Account.objects.values_list('user_id', flat=True))
    keys = _keys(list(people.values_list('pk', 'username')))
    taken = set(Account.objects.values_list('username_key', flat=True))
    rows = []
    for pk, key in keys.items():
        if pk in existing:
            continue
        if key in taken:
            suffix = f'~{pk}'
            key = key[:KEY_LENGTH - len(suffix)] + suffix
        taken.add(key)
        rows.append(Account(user_id=pk, username_key=key))
    Account.objects.bulk_create(rows, batch_size=BATCH)


class Migration(migrations.Migration):

    dependencies = [
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
        ('workers', '0051_account_project_owner'),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
