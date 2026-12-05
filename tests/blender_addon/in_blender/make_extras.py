# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Build the extras of spec tests 20 and 21 in a scratch folder (nothing is committed).

::

    blender --background --factory-startup --python-exit-code 3 --python make_extras.py -- <folder> <result.json>

- ``<folder>/gnlib/gnlib.blend``: the probe's Geometry Nodes disk bake
  (object ``GNBake``, baked to ``//gnbake/``), to be linked;
- ``<folder>/extras/extras.blend``: the chunk 0 probe's extras
  (``tools/blender_addon_probe/in_blender/probe_extras.py``: a sound, a font,
  a movie, a fluid cache and a volume sequence, a Geometry Nodes disk bake,
  an external point cache, an Alembic file), plus a file in the external
  point cache's folder (so it holds data), a dynamic paint canvas and an
  Ocean modifier that were never baked or evaluated (defaults that must not
  be listed),
  and ``GNBake`` linked from ``gnlib.blend``.

The result JSON has ``built`` (``"ok"`` or the error per step) and the
linked bake's ``bake_id``.
"""

import json
import shutil
import sys
from pathlib import Path

import bpy

PROBE = Path(__file__).resolve().parents[3] / "tools" / "blender_addon_probe" / "in_blender"
sys.path.insert(0, str(PROBE))

import probe_extras  # noqa: E402


def save(path):
    bpy.ops.wm.save_as_mainfile(filepath=str(path), relative_remap=False)


def make_library(folder):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = folder / "gnlib" / "gnlib.blend"
    path.parent.mkdir(parents=True, exist_ok=True)
    save(path)
    probe_extras.add_gn_bake(path.parent)
    save(path)
    return path


def external_cache_data(folder):
    """One cache file in ``//extcache/``, the probe's external point cache folder."""
    cache = folder / "extcache"
    cache.mkdir(exist_ok=True)
    (cache / "ext_000001_00.bphys").write_bytes(b"BPHYSICS")


def never_baked(_folder):
    """A dynamic paint canvas (``use_disk_cache`` on by default) and an Ocean modifier, neither baked.

    The object is kept out of every scene (a fake user keeps it in the file),
    since an evaluated canvas writes its frames to ``blendcache_<file>/`` at
    once; the frames it wrote while it was built are removed after the last
    save (``main``).
    """
    bpy.ops.mesh.primitive_plane_add()
    obj = bpy.context.active_object
    obj.name = "NeverBaked"
    obj.modifiers.new("Paint", "DYNAMIC_PAINT")
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.dpaint.type_toggle(type='CANVAS')
    obj.modifiers.new("Ocean", "OCEAN")
    obj.use_fake_user = True
    bpy.context.scene.collection.objects.unlink(obj)


def link_bake(library):
    def link(_folder):
        with bpy.data.libraries.load(str(library), link=True, relative=True) as (_src, dst):
            dst.objects = ["GNBake"]
        obj = dst.objects[0]
        bpy.context.scene.collection.objects.link(obj)
        RESULT["bake_id"] = obj.modifiers["GN"].bakes[0].bake_id
    return link


RESULT = {"built": {}}


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    folder, result_path = Path(argv[0]).resolve(), Path(argv[1])
    library = make_library(folder)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    extras = folder / "extras" / "extras.blend"
    extras.parent.mkdir(parents=True, exist_ok=True)
    save(extras)
    for build in probe_extras.BUILDERS + [external_cache_data, never_baked, link_bake(library)]:
        try:
            build(extras.parent)
            RESULT["built"][getattr(build, "__name__", "link")] = "ok"
        except Exception as exc:  # recorded; the runner fails on any step that is not "ok"
            RESULT["built"][build.__name__] = "%s: %s" % (type(exc).__name__, exc)
    save(extras)
    shutil.rmtree(extras.parent / "blendcache_extras", ignore_errors=True)  # see never_baked
    result_path.write_text(json.dumps(RESULT, indent=1), encoding="utf-8")


main()
