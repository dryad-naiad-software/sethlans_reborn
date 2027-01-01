# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Removal of a deleted project's scene folder, logged (Blender scenes SC-UP-10).

Used by the project delete and by a scene upload whose project went away.
It stays a module of its own that imports only :mod:`.media_remove` and
:mod:`.media_sweep_age`: a serializer uses it, so it must not lead back to the serializers (#630).
"""

import logging
import uuid

from . import media_remove
from .media_sweep_age import KEEP_UNKNOWN_DAYS

logger = logging.getLogger(__name__)


def remove_scene_folder(project_pk):
    """SC-UP-10: remove ``SCENE_ROOT/<uuid>`` of a deleted Blender project; returns whether it is gone."""
    name = str(uuid.UUID(str(project_pk)))
    try:
        gone = media_remove.remove_scene_folder(name)
    except ValueError as exc:
        logger.warning("Not removing the scene folder %s of deleted project: %s", name, exc)
        return False
    if gone:
        logger.info("Removed the scene folder of deleted project %s.", name)
    else:
        logger.warning("Could not remove the scene folder of deleted project %s; a server start removes it once it is "
                       "%s days old.", name, KEEP_UNKNOWN_DAYS)
    return gone
