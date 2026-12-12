# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Worker management WM-ST-1, step 2 of 3: fill the new columns of the
# existing rows, in ascending pk, each row with ``.filter(pk=...).update()``
# on the new columns only.  Each row gets its own uuid4 (a callable default in
# AddField is evaluated once for the whole table).  The name cleaning and
# suffix rule below is a FROZEN COPY of ``services/worker_names.py`` (WM-NM-3,
# WM-NM-4): never replace it with an import of live code.

import re
import uuid

from django.db import migrations

MAX_NAME_LENGTH = 63
MAX_SUFFIX = 999
FALLBACK = 'worker'
OUTSIDE_RE = re.compile(r'[^A-Za-z0-9 ._()-]')
SPACES_RE = re.compile(r' +')


def tidy(text):
    return SPACES_RE.sub(' ', text.strip(' '))


def has_real_character(text):
    return any(char not in '. ' for char in text)


def name_from_hostname(hostname):
    text = tidy(OUTSIDE_RE.sub('-', hostname or ''))[:MAX_NAME_LENGTH].rstrip(' ')
    return text if has_real_character(text) else FALLBACK


def first_free(base, taken_keys):
    """The base, else the first free "<base> (n)" for n in 2..999; None when none is."""
    if base.casefold() not in taken_keys:
        return base
    for number in range(2, MAX_SUFFIX + 1):
        suffix = f' ({number})'
        candidate = f'{base[:MAX_NAME_LENGTH - len(suffix)].rstrip(" ")}{suffix}'
        if candidate.casefold() not in taken_keys:
            return candidate
    return None


def fill(apps, schema_editor):
    Worker = apps.get_model('workers', 'Worker')
    taken = set()
    for pk, hostname, last_seen in list(Worker.objects.order_by('pk').values_list('pk', 'hostname', 'last_seen')):
        base = name_from_hostname(hostname)
        name = first_free(base, taken)
        if name is None:
            # 999 rows cut to one base: a unique key still has to exist.
            name = f'{base[:MAX_NAME_LENGTH - 9]}-{pk}'
        taken.add(name.casefold())
        Worker.objects.filter(pk=pk).update(
            uuid=uuid.uuid4(), name=name, name_key=name.casefold(), first_seen=last_seen,
        )


class Migration(migrations.Migration):

    dependencies = [
        ('workers', '0041_worker_management_fields'),
    ]

    operations = [
        migrations.RunPython(fill, migrations.RunPython.noop),
    ]
