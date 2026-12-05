# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spec test 20 in real Blender: the scene facts (BA-PF-3, BA-PF-4, BA-UP-4).

::

    blender --background --factory-startup --online-mode --python-exit-code 3 --python case_facts.py --
            <result.json> <fixtures folder> <extras.blend or ""> <reason the extras were skipped or "">
"""

import os
import sys

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, VERSION, Skip, args, enable, expect, module, open_blend  # noqa: E402

ARGS = args()
FIXTURES, EXTRAS, EXTRAS_SKIPPED = ARGS[1], ARGS[2], ARGS[3]
enable()
scene_facts = module("glue.scene_facts")
paths = module("core.paths")


def read():
    return scene_facts.read(bpy.context)


def everything(facts):
    return facts.missing_files + facts.unpackable + facts.packable_files


def ends(items, *tail):
    """The items whose path ends with the path parts ``tail``."""
    return [i for i in items if os.path.normpath(i.path).split(os.sep)[-len(tail):] == list(tail)]


def roots():
    return [r for r in (bpy.utils.resource_path('LOCAL'), bpy.utils.resource_path('SYSTEM')) if r]


def no_empty_and_no_resources(facts):
    found = everything(facts)
    expect(all(i.path for i in found), "an empty path is listed")
    under = [i.path for i in found if any(paths.is_under(i.path, root) for root in roots())]
    expect(not under, f"paths under Blender's resources: {under}")


_MIXED = []


def mixed():
    """The facts of mixed.blend with its UDIM tile 1002 removed (read once; the file stays open)."""
    if not _MIXED:
        os.remove(os.path.join(FIXTURES, "udim", "c.1002.png"))  # one tile missing: checked one by one
        open_blend(os.path.join(FIXTURES, "mixed.blend"))
        _MIXED.append(read())
    return _MIXED[0]


@CASES.case
def mixed_unpackable_kinds():
    """BA-PF-4: mixed.blend lists the image sequence, the linked library's texture (linked) and the disk cache."""
    found = mixed().unpackable
    expect([i.kind for i in ends(found, "seq", "f_0001.png")] == ['image'], f"sequence: {found}")
    expect([i.kind for i in ends(found, "lib", "wood.png")] == ['linked'], f"linked texture: {found}")
    expect([i.kind for i in ends(found, "blendcache_mixed")] == ['cache'], f"disk cache: {found}")
    expect(not ends(found, "lib", "props.blend") and not ends(found, "tex", "red.png"), "a packable file is listed")


@CASES.case
def missing_files_tile_by_tile():
    """BA-PF-3 PF-W1: the missing image and the one missing UDIM tile, never the token path."""
    facts = mixed()
    missing = facts.missing_files
    expect(ends(missing, "tex", "missing.png") and ends(missing, "udim", "c.1002.png"), f"missing: {missing}")
    expect(not ends(missing, "udim", "c.1001.png") and ends(facts.packable_files, "udim", "c.1001.png"), "tile 1001")
    expect(not any("<UDIM>" in i.path for i in everything(facts)), "a token path is listed")


@CASES.case
def mixed_paths_clean():
    """BA-PF-4: no listed path is empty or under Blender's own resources (mixed.blend)."""
    no_empty_and_no_resources(mixed())


@CASES.case
def file_output_and_osl():
    """BA-PF-3 PF-W5, PF-W10: the File Output node and Open Shading Language are found."""
    facts = mixed()
    expect(facts.has_file_output_node and facts.uses_osl, f"file output {facts.has_file_output_node}, "
                                                          f"OSL {facts.uses_osl}")


@CASES.case
def engine_names_map():
    """BA-UP-4: this version's Cycles and Eevee names map to the farm's engines."""
    engines = module("core.payloads").ENGINES
    expect(engines[mixed().engine] == 'CYCLES', "Cycles")
    eevee = 'BLENDER_EEVEE' if VERSION >= (5, 0, 0) else 'BLENDER_EEVEE_NEXT'
    bpy.context.scene.render.engine = eevee
    facts = read()
    bpy.context.scene.render.engine = 'CYCLES'
    expect(facts.engine == eevee and engines[facts.engine] == 'BLENDER_EEVEE_NEXT', f"Eevee: {facts.engine}")


@CASES.case
def check_lists_findings():
    """BA-PF-1, BA-ZIP-1: Check lists not connected, missing and File Output; in-folder unpackables are carried by the zip."""
    mixed()
    bpy.ops.sethlans.check()
    codes = {f.code for f in module("glue.state").STATE.findings}
    expect({'PF-E2', 'PF-W1', 'PF-W5'} <= codes and 'PF-W2' not in codes, f"codes: {sorted(codes)}")


@CASES.case
def brush_assets_dropped():
    """BA-PF-4: Blender's own brush asset files (brush45.blend) are in no list."""
    if VERSION < (4, 3, 0):
        raise Skip("brush assets came with Blender 4.3")
    open_blend(os.path.join(FIXTURES, "brush45.blend"))
    own = [p for p in bpy.utils.blend_paths(absolute=True, packed=False, local=False)
           if any(paths.is_under(p, root) for root in roots())]
    expect(own, "blend_paths lists no resource path, so the case shows nothing")
    no_empty_and_no_resources(read())


def extras():
    if not EXTRAS:
        raise Skip(EXTRAS_SKIPPED or "the extras were not built")
    if os.path.normcase(bpy.data.filepath) != os.path.normcase(EXTRAS):
        open_blend(EXTRAS)
    return read()


@CASES.case
def extras_caches_found():
    """BA-PF-4: the walk finds the external point cache and the fluid cache; unbaked defaults are not listed."""
    facts = extras()
    expect([i.kind for i in ends(facts.unpackable, "extcache")] == ['cache'], f"external: {facts.unpackable}")
    expect([i.kind for i in ends(facts.unpackable, "fluidcache")] == ['cache'], f"fluid: {facts.unpackable}")
    temp = [i.path for i in everything(facts) if paths.is_under(i.path, bpy.app.tempdir)]
    expect(not temp and not ends(everything(facts), "blendcache_extras"), f"unbaked defaults listed: {temp}")
    no_empty_and_no_resources(facts)


@CASES.case
def extras_volume_sequence():
    """BA-PF-4: the volume sequence is listed with its reason."""
    found = ends(extras().unpackable, "vdbseq", "v_0001.vdb")
    expect([(i.kind, i.reason) for i in found] == [('volume', "only the first frame would be packed")], f"{found}")


@CASES.case
def extras_local_bake_only_on_4_2():
    """BA-PF-4: a local object's Geometry Nodes disk bake is in PF-W2 on 4.2 only (packed from 4.3)."""
    facts = extras()
    obj = next(o for o in bpy.data.objects if o.name == "GNBake" and o.library is None)
    folder = os.path.join(os.path.dirname(EXTRAS), "gnbake", str(obj.modifiers["GN"].bakes[0].bake_id))
    listed = [i for i in facts.unpackable if paths.path_key(i.path) == paths.path_key(folder)]
    packable = [i for i in facts.packable_files if paths.path_key(i.path) == paths.path_key(folder)]
    if VERSION < (4, 3, 0):
        expect(len(listed) == 1 and not packable, f"4.2 lists the bake: {facts.unpackable}")
    else:
        expect(not listed and len(packable) == 1, f"bake listed on {VERSION}: {listed}")


@CASES.case
def extras_linked_bake():
    """BA-PF-4: a linked object's disk bake is listed as linked, at its path relative to the library file."""
    facts = extras()
    obj = next(o for o in bpy.data.objects if o.name == "GNBake" and o.library is not None)
    library_dir = os.path.dirname(bpy.path.abspath(obj.library.filepath))
    folder = os.path.join(library_dir, "gnbake", str(obj.modifiers["GN"].bakes[0].bake_id))
    listed = [i for i in facts.unpackable if paths.path_key(i.path) == paths.path_key(folder)]
    expect([i.kind for i in listed] == ['linked'] and os.path.isdir(folder), f"{folder}: {facts.unpackable}")


CASES.run(ARGS[0])
