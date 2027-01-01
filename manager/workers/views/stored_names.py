# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The name of a picture a worker sent: its ending follows the picture's real format.

The name is corrected, never a reason to refuse: a render that took hours is not lost for its name, and workers
always send a fitting one (a job's pattern must end as its format does).  The zip of an animation, the web app and
``/media/`` all go by the ending, so a fitting one is also what they need.  Each format has one ending, in lower
case (``.JPEG`` becomes ``.jpg``), the one the frames zip accepts.  A name too long for the
file system is cut in front of its ending.
"""

import os

from ..constants import FORMAT_EXTENSIONS, PILLOW_FORMAT_NAMES, PILLOW_OPEN_FORMATS
from ..picture_work import open_picture
from .upload_helpers import _check_exr_hdr_magic, sanitize_filename

_ENDINGS = {
    **{pillow_name: FORMAT_EXTENSIONS[name] for name, pillow_name in PILLOW_FORMAT_NAMES.items()},
    'MPO': FORMAT_EXTENSIONS['JPEG'],  # Pillow's name for a JPEG with more pictures behind the first
}
# What may be replaced by the right ending; anything else stays in the name, in front of it (``render_0001``,
# ``render.0001``), so that no frame number is lost.
_PICTURE_ENDINGS = frozenset(FORMAT_EXTENSIONS.values()) | {'.jpeg', '.tiff'}


# In bytes, the ending included: most file systems allow 255, and the storage may add a few characters of its own.
MAX_NAME_BYTES = 200


def picture_ending(file_obj):
    """The ending of the picture in ``file_obj``, from its content; the file is left at its start.

    Raises:
        Exception: as Pillow does, for a file that is none of the supported pictures.
    """
    kind = _check_exr_hdr_magic(file_obj)
    if kind:
        return f'.{kind}'
    try:
        with open_picture(file_obj, PILLOW_OPEN_FORMATS) as image:
            return _ENDINGS[image.format]
    finally:
        file_obj.seek(0)


def stored_name(file_obj):
    """The safe name to store the checked picture ``file_obj`` under."""
    name = sanitize_filename(file_obj.name or '')
    stem, ending = os.path.splitext(name)
    if ending.lower() not in _PICTURE_ENDINGS:
        stem = name
    ending = picture_ending(file_obj)
    stem = stem.encode()[:MAX_NAME_BYTES - len(ending)].decode(errors='ignore')  # never half a character
    return f'{stem}{ending}'
