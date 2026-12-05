# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Spec test 21 in real Blender: the packing child (BA-PK-1, PF-E11, PF-E12).

The child is started as the send task starts it (``core/pack_child.py``),
with the glue's ``SendPlan`` paths (Blender's binary, ``glue/pack_script.py``,
the add-on's user folder), from a session that has the fixture open::

    blender --background --factory-startup --online-mode --python-exit-code 3 --python case_pack.py --
            <result.json> <fixtures folder> <extras.blend or ""> <reason the extras were skipped or "">
"""

import hashlib
import os
import sys
import threading

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, VERSION, Skip, args, enable, expect, module, open_blend  # noqa: E402

ARGS = args()
FIXTURES, EXTRAS, EXTRAS_SKIPPED = ARGS[1], ARGS[2], ARGS[3]
enable()
pack_child, preflight, paths = module("core.pack_child"), module("core.preflight"), module("core.paths")
plan, scene_facts = module("glue.plan"), module("glue.scene_facts")


class Packed:
    """One child run: exit code, report, the copy's path and the plan it ran with."""

    def __init__(self, drop_last_arg=False):
        self.plan = plan.build_plan(bpy.context)
        workdir = pack_child.make_workdir(self.plan.store_folder)
        self.out, report, log = pack_child.workdir_files(workdir)
        argv = pack_child.child_argv(self.plan.binary_path, self.plan.blend_path, self.plan.pack_script,
                                     self.out, report, self.plan.store_folder)
        self.code = pack_child.run_child(argv[:-1] if drop_last_arg else argv, log, threading.Event())
        self.report = pack_child.read_report(report) if self.code == 0 else None

    def leftover(self, *tail):
        return [e for e in self.report['leftover'] if os.path.normpath(e['path']).split(os.sep)[-len(tail):] == list(tail)]


def red_image():
    """packable.blend's ``//tex/red.png`` image."""
    return next(i for i in bpy.data.images if i.filepath.replace("\\", "/").endswith("tex/red.png"))


def digest(path):
    with open(path, 'rb') as handle:
        return hashlib.sha256(handle.read()).hexdigest()


def no_empty(packed):
    expect(all(e['path'] for e in packed.report['leftover']), "an empty leftover path")


@CASES.case
def packable_copy():
    """BA-PK-1: packable.blend's copy has red.png packed; the session's is_dirty and the file's bytes are unchanged."""
    blend = os.path.join(FIXTURES, "packable.blend")
    open_blend(blend)
    before = bpy.data.is_dirty, digest(blend)
    packed = Packed()
    expect(packed.code == 0 and packed.report['refused'] == [], f"exit {packed.code}, {packed.report}")
    expect(pack_child.check_output(packed.out) > 0 and not packed.report['leftover'], f"{packed.report}")
    expect((bpy.data.is_dirty, digest(blend)) == before, "the open session or the file changed")
    open_blend(packed.out)
    expect(red_image().packed_file is not None, "red.png is not packed in the copy")


@CASES.case
def mixed_leftovers():
    """BA-PK-1: mixed.blend's leftovers name the sequence and the disk cache, not the library or the UDIM image."""
    open_blend(os.path.join(FIXTURES, "mixed.blend"))
    packed = Packed()
    expect(packed.code == 0 and packed.report['scene'] == "Main", f"exit {packed.code}, {packed.report}")
    expect([e['kind'] for e in packed.leftover("seq", "f_0001.png")] == ['image'], f"{packed.report['leftover']}")
    expect([e['kind'] for e in packed.leftover("blendcache_mixed")] == ['cache'], f"{packed.report['leftover']}")
    expect([e['kind'] for e in packed.leftover("lib", "wood.png")] == ['linked'], f"{packed.report['leftover']}")
    udim = [e for e in packed.report['leftover'] if "udim" in os.path.normpath(e['path']).split(os.sep)]
    expect(not packed.leftover("lib", "props.blend") and not udim, f"library or UDIM listed: {packed.report}")
    no_empty(packed)


@CASES.case
def scene_switched_after_saving():
    """PF-E11: the report names the saved active scene, not one the window switched to after saving."""
    open_blend(os.path.join(FIXTURES, "mixed.blend"))
    window = bpy.context.window_manager.windows[0]
    window.scene = bpy.data.scenes["NoCam"]
    packed = Packed()
    expect(packed.report['scene'] == "Main" and packed.plan.scene_name == "NoCam", f"{packed.report['scene']}")
    found = preflight.pack_findings(packed.report, pack_child.check_output(packed.out),
                                    scene_facts.read(bpy.context), packed.plan)
    expect('PF-E11' in {f.code for f in found}, f"{found}")


def refused_file(name, change):
    """packable.blend changed by ``change(user_folder)`` and saved as ``name``; the child's run on it."""
    open_blend(os.path.join(FIXTURES, "packable.blend"))
    folder = plan.user_folder()
    target = change(folder)
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(FIXTURES, name), relative_remap=False)
    packed = Packed()
    refused = packed.report['refused'] if packed.report else None
    expect(packed.code == 0 and refused and all(paths.names_folder(p, folder) for p in refused), f"{packed.report}")
    expect(paths.path_key(target) in [paths.path_key(p) for p in refused], f"{target} not in {refused}")
    expect(not os.path.exists(packed.out), "a copy was saved")
    found = preflight.pack_findings(packed.report, None, scene_facts.read(bpy.context), packed.plan)
    expect([f.code for f in found] == ['PF-E12'], f"{found}")


def image_spelled(name, spell):
    """PF-E12 for red.png pointed at ``spell(user folder)/store.json``; skipped when ``spell`` gives ``None``."""
    folder = plan.user_folder()
    with open(os.path.join(folder, "store.json"), 'wb') as handle:  # a file to steal, as in the review
        handle.write(b"{}")
    spelled = spell(folder)
    if spelled is None:
        raise Skip(spell.__doc__)

    def change(_folder):
        image = red_image()
        image.filepath = os.path.join(spelled, "store.json")
        return image.filepath

    refused_file(name, change)


@CASES.case
def cache_folder_in_user_folder():
    """PF-E12: an external point cache folder inside the add-on's user folder is refused (4.2 and 4.5 too)."""
    def change(folder):
        bpy.ops.mesh.primitive_plane_add()
        obj = bpy.context.active_object
        obj.modifiers.new("Particles", "PARTICLE_SYSTEM")
        cache = obj.particle_systems[0].point_cache
        cache.use_external = True
        cache.filepath = os.path.join(folder, "cache") + os.sep
        return cache.filepath

    refused_file("refuse_cache.blend", change)


@CASES.case
def image_in_user_folder():
    """PF-E12: an image path pointing into the add-on's user folder is refused."""
    def change(folder):
        image = red_image()
        image.filepath = os.path.join(folder, "connection.json")
        return image.filepath

    refused_file("refuse_image.blend", change)


def device_form(folder):
    """device-namespace paths are Windows-only"""
    return "\\\\?\\" + folder if os.name == 'nt' else None


def share_form(folder):
    """no administrative share of this drive is reachable here (Windows only)"""
    drive, rest = os.path.splitdrive(folder)
    share = f"\\\\localhost\\{drive[:1]}${rest}"
    return share if os.name == 'nt' and drive.endswith(":") and os.path.isdir(share) else None


def upper_form(folder):
    """this file system tells the upper-case folder apart"""
    upper = folder.upper()
    same = upper != folder and os.path.isdir(upper) and os.path.samefile(upper, folder)
    return upper if same else None


@CASES.case
def image_in_user_folder_device_path():
    """PF-E12 (security B1): an image path into the user folder written as a \\\\?\\ device path is refused."""
    image_spelled("refuse_device.blend", device_form)


@CASES.case
def image_in_user_folder_share():
    """PF-E12 (security B1): an image path into the user folder through \\\\localhost\\<drive>$ is refused."""
    image_spelled("refuse_share.blend", share_form)


@CASES.case
def image_in_user_folder_other_case():
    """PF-E12 (security B1): an upper-case spelling of the user folder is refused on a case-insensitive file system."""
    image_spelled("refuse_case.blend", upper_form)


@CASES.case
def raising_script_exits_3():
    """BA-PK-1: a packing script that raises exits 3 (--python-exit-code before --python)."""
    open_blend(os.path.join(FIXTURES, "packable.blend"))
    expect(Packed(drop_last_arg=True).code == pack_child.EXIT_SCRIPT_ERROR, "not exit 3")


def extras():
    if not EXTRAS:
        raise Skip(EXTRAS_SKIPPED or "the extras were not built")
    open_blend(EXTRAS)
    packed = Packed()
    expect(packed.code == 0, f"exit {packed.code}")
    return packed


@CASES.case
def extras_leftovers():
    """BA-PK-1: the extras' leftovers: the volume sequence, the local bake on 4.2 only, the linked bake always."""
    packed = extras()
    expect([e['kind'] for e in packed.leftover("vdbseq", "v_0001.vdb")] == ['volume'], f"{packed.report}")
    local = next(o for o in bpy.data.objects if o.name == "GNBake" and o.library is None)
    linked = next(o for o in bpy.data.objects if o.name == "GNBake" and o.library is not None)
    local_bake = packed.leftover("extras", "gnbake", str(local.modifiers["GN"].bakes[0].bake_id))
    linked_bake = packed.leftover("gnlib", "gnbake", str(linked.modifiers["GN"].bakes[0].bake_id))
    expect([e['kind'] for e in local_bake] == (['cache'] if VERSION < (4, 3, 0) else []), f"local: {local_bake}")
    expect([e['kind'] for e in linked_bake] == ['linked'], f"linked: {packed.report['leftover']}")
    no_empty(packed)


CASES.run(ARGS[0])
