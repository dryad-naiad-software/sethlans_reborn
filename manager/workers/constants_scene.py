# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender scene constants (Blender scenes SC-UP, SC-AS, SC-RD-2).

``SceneKind`` is what an uploaded scene file is (decided by its extension
and its first bytes, SC-UP-1); ``SceneStatus`` is where its scene read
stands (SC-AS-1). The texts are the API's messages.
"""
from django.db import models

from shared.blend_reader.scene import MAXFRAME as MAX_BLENDER_FRAME  # #645: the highest frame Blender has

GIB = 1024 ** 3

# SC-UP-1: the largest scene file (the old ``MAX_BLEND_FILE_SIZE``).
MAX_SCENE_FILE_SIZE = 10 * GIB

# SC-UP-4: a zip holding more ``.blend`` files than this is refused.
MAX_BLEND_CANDIDATES = 100

# Field sizes of the Asset scene columns (SC-AS-1).
SCENE_KIND_LENGTH = 8
SCENE_STATUS_LENGTH = 8
FILE_NAME_LENGTH = 255
BLEND_PATH_LENGTH = 1024
SCENE_ERROR_LENGTH = 500


class SceneKind(models.TextChoices):
    """The kind of an uploaded scene file; also its stored extension (SC-UP-3)."""
    BLEND = 'blend', '.blend file'
    ZIP = 'zip', '.zip with a .blend inside'


class SceneStatus(models.TextChoices):
    """Where the scene read of an asset stands (SC-AS-1); blank for Unreal assets and old rows."""
    READY = 'ready', 'Ready'
    CHOOSE = 'choose', 'Choose the .blend'
    FAILED = 'failed', 'Read failed'


# SC-UP-1, SC-UP-3, SC-UP-4, SC-UP-5 messages.
WRONG_EXTENSION = "Only .blend or .zip files are accepted."
WRONG_MAGIC = "File does not appear to be a valid .blend or .zip file."
NOT_REPLACEABLE = "The scene file cannot be replaced; upload a new asset."
NO_BLEND_IN_ZIP = "The zip holds no .blend file."
TOO_MANY_BLENDS = f"The zip holds more than {MAX_BLEND_CANDIDATES} .blend files."
BLEND_PATH_TOO_LONG = f"A .blend path in the zip is longer than {BLEND_PATH_LENGTH} characters."
NOT_A_CANDIDATE = "Not a .blend file in this zip."
ALREADY_CHOSEN = "The .blend was already chosen."
NOT_A_ZIP_ASSET = "Only a .zip scene has a .blend to choose."
BLEND_PATH_ON_UPDATE = "The .blend is chosen with choose-blend, not by an update."
NOT_FAILED = "Only a scene whose read failed can be read again."

# SC-UP-6, SC-UP-7 messages (under ``asset_id`` and the frame keys).
CHOOSE_FIRST = "Choose the .blend inside the zip first."
UPLOAD_AGAIN = "Upload the scene again."
NEGATIVE_FRAME = "Blender frames below 0 are not supported."
FRAME_TOO_HIGH = f"Blender frames above {MAX_BLENDER_FRAME} are not supported."
# #551: a standalone Blender job renders one frame.
FRAME_RANGE = (
    "A Blender job renders a single frame: end_frame must equal start_frame. "
    "Use animations/ to render a range (one job per frame)."
)


def needs_newer_message(min_blender, version):
    """SC-UP-6: the job's Blender version is older than the scene needs."""
    return f"This scene needs Blender {min_blender} or newer; the job uses {version}."
