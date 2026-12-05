# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Opened by ``case_zip.py`` in a fresh Blender: what the extracted project's ``.blend`` finds on disk.

::

    blender --background --factory-startup --python zip_verify.py -- <extracted .blend> <result.json> <frames of the sequence>

The result JSON holds ``libraries`` (file, exists, packed) and ``images``: per image (name, library file or ``""``, packed,
source, ``paths``: the
``bpy.path.abspath`` of the image, with the frame numbers of a sequence, and ``exists`` for each).
"""

import json
import os
import re
import sys

import bpy

argv = sys.argv[sys.argv.index("--") + 1:]
blend, out, FRAMES = argv[0], argv[1], int(argv[2])
bpy.ops.wm.open_mainfile(filepath=blend, load_ui=False)


def frame_paths(image):
    """Every file the image reads: its one path, or one per frame of a sequence."""
    base = bpy.path.abspath(image.filepath, library=image.library)
    if image.source != 'SEQUENCE':
        return [base]
    folder, name = os.path.split(base)
    digits = list(re.finditer(r"\d+", name))[-1]
    first = int(digits.group())
    return [os.path.join(folder, name[:digits.start()] + str(first + n).zfill(len(digits.group())) + name[digits.end():])
            for n in range(FRAMES)]


images = []
for image in bpy.data.images:
    if image.type not in {'IMAGE'}:
        continue
    paths = [] if image.packed_file else frame_paths(image)
    images.append({"name": image.name, "library": image.library.filepath if image.library else "",
                   "packed": image.packed_file is not None, "source": image.source, "filepath": image.filepath,
                   "paths": [{"path": p, "exists": os.path.exists(p)} for p in paths]})
libraries = [{"filepath": lib.filepath, "exists": os.path.exists(bpy.path.abspath(lib.filepath)),
              "packed": lib.packed_file is not None} for lib in bpy.data.libraries]
with open(out, 'w', encoding='utf-8') as handle:
    json.dump({"images": images, "libraries": libraries}, handle, indent=1)
