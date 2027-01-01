# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Shared set-up of the start sweep unit tests (video-output VO-DEL-6): a
temporary ``MEDIA_ROOT`` with real files, and the sweep's database reads
mocked where the sweep makes them (the manager id, the ``Project``
queries, the installed models' file fields and the version sweep, which
has its own tests).  "Old" means a modification time 31 days back (#927).
"""

import os
import time
import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

from django.db import models

from workers.services import media_sweep, media_sweep_files, sequence_delete

MANAGER = 'a9f0c1d2-0000-4000-8000-000000000001'
LIVE = '0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0'
GONE = '1a2b3c4d-5e6f-4a5b-8c7d-9e8f7a6b5c4d'
RACED = '2b3c4d5e-6f70-4b5c-9d8e-0f9a8b7c6d5e'
YOUNG = '3c4d5e6f-7081-4c5d-8e9f-1a0b9c8d7e6f'
REFERENCED = f'assets/{LIVE}/outputs/job-1/ref.png'


def make(media, *names):
    """Each ``/``-separated name as a small file under ``media``; returns their paths."""
    paths = []
    for name in names:
        path = media.joinpath(*name.split('/'))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b'data')
        paths.append(path)
    return paths


def age(media, *names, days=31):
    """Set each name's modification time ``days`` back (children before their folders)."""
    old = time.time() - days * 86400
    for name in names:
        os.utime(media.joinpath(*name.split('/')), (old, old))


def file_model(values):
    """A model with one text field and one ``ImageField`` whose stored names are ``values``."""
    model = MagicMock()
    model._meta.proxy = False
    model._meta.get_fields.return_value = [models.CharField(name='name', max_length=5),
                                           models.ImageField(name='thumbnail')]
    model._base_manager.order_by.return_value.filter.return_value.values_list.return_value.iterator.return_value = [
        (value,) for value in values]
    return model


def make_media(settings, tmp_path):
    """A temporary ``MEDIA_ROOT`` whose marker names this manager, and an empty ``SCENE_ROOT``."""
    root = tmp_path / 'media'
    root.mkdir()
    (root / media_sweep.MARKER).write_text(MANAGER, encoding='utf-8')
    settings.MEDIA_ROOT = str(root)
    settings.SCENE_ROOT = tmp_path / 'scenes'
    return root


def mock_orm(mocker):
    """The sweep's database reads: one live project (``LIVE``), one stored file (``REFERENCED``);
    ``RACED`` is a project created between the listing and the re-check."""
    mocker.patch.object(media_sweep, '_manager_id', return_value=MANAGER)
    project = mocker.patch('workers.models.Project')
    project.objects.exists.return_value = True
    project.objects.values_list.return_value = [uuid.UUID(LIVE)]
    project.objects.filter.side_effect = lambda pk: MagicMock(**{'exists.return_value': pk == RACED})
    model = file_model([REFERENCED, ''])
    mocker.patch.object(media_sweep_files, 'apps').get_models.return_value = [model]
    versions = mocker.patch.object(sequence_delete, 'remove_orphan_folders', return_value=0)
    return SimpleNamespace(project=project, model=model, versions=versions)
