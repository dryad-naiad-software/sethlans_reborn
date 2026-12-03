# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Storage of uploaded scene files outside ``/media/`` (Blender scenes SC-UP-3).

``SceneStorage`` keeps files under ``settings.SCENE_ROOT``, read each time
it is used, so migrations stay free of paths and ``override_settings``
works. It takes no constructor arguments; its dotted path
(``workers.storage.SceneStorage``) is permanent once migrated. Scene files
have no URL: ``url()`` raises instead of falling back to ``MEDIA_URL``.
Workers download a scene through ``GET /api/assets/<id>/scene/`` (SC-UP-8).
"""
import os

from django.conf import settings
from django.core.files.storage import FileSystemStorage
from django.utils.deconstruct import deconstructible

NO_URL = "scene files have no URL"


@deconstructible(path='workers.storage.SceneStorage')
class SceneStorage(FileSystemStorage):
    """A ``FileSystemStorage`` rooted at ``settings.SCENE_ROOT``, with no URL."""

    def __init__(self):
        super().__init__()

    @property
    def base_location(self):
        return str(settings.SCENE_ROOT)

    @property
    def location(self):
        return os.path.abspath(self.base_location)

    def url(self, name):
        raise ValueError(NO_URL)
