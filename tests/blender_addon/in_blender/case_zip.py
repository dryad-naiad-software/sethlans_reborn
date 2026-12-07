# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
In real Blender: the zip of the project folder finds an image sequence and a library's texture (BA-ZIP-2).

Run like ``case_pack.py``::

    blender --background --factory-startup --online-mode --python-exit-code 3 --python case_zip.py --
            <result.json> <fixtures folder> <extras.blend or ""> <reason the extras were skipped or "">

The case builds a project folder (an image sequence used by an image texture, a library under ``lib/`` whose
material uses ``//tex/x.png`` from ``lib/``), packs it with the real child, selects and builds the zip as
``core/send.py`` does, extracts it and opens the extracted ``.blend`` in a fresh Blender (``zip_verify.py``).
How each image resolved is written next to the result as ``zip_resolution.json``.
"""

import json
import os
import shutil
import struct
import subprocess
import sys
import threading
import zipfile
import zlib

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from harness import CASES, args, enable, expect, module, open_blend  # noqa: E402

ARGS = args()
RESULT, FIXTURES = ARGS[0], ARGS[1]
HERE = os.path.dirname(os.path.abspath(__file__))
enable()
pack_child, plan, scene_facts = module("core.pack_child"), module("glue.plan"), module("glue.scene_facts")
zip_package = module("core.zip_package")


def write_png(path):
    """A 1x1 PNG at ``path``."""
    def chunk(tag, data):
        body = tag + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")) + chunk(b"IEND", b""))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'wb') as handle:
        handle.write(data)


def textured_material(name, image):
    material = bpy.data.materials.new(name)
    material.use_nodes = True
    node = material.node_tree.nodes.new("ShaderNodeTexImage")
    node.image = image
    return material


def build_library(folder):
    """``lib/props.blend``: material ``LibMat`` with the image ``//tex/x.png`` (so ``lib/tex/x.png``)."""
    write_png(os.path.join(folder, "lib", "tex", "x.png"))
    bpy.ops.wm.read_factory_settings(use_empty=True)
    path = os.path.join(folder, "lib", "props.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    image = bpy.data.images.load(os.path.join(folder, "lib", "tex", "x.png"))
    image.filepath = "//tex/x.png"  # relative to lib/, not an absolute path
    textured_material("LibMat", image).use_fake_user = True
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return path


def build_project(folder):
    """``main.blend``: an image sequence ``seq/frame_0001..3.png`` and ``LibMat`` linked from the library."""
    library = build_library(folder)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for n in (1, 2, 3):
        write_png(os.path.join(folder, "seq", f"frame_{n:04d}.png"))
    sequence = bpy.data.images.load(os.path.join(folder, "seq", "frame_0001.png"))
    sequence.source = 'SEQUENCE'
    textured_material("SeqMat", sequence)
    sequence.use_fake_user = True
    with bpy.data.libraries.load(library, link=True, relative=True) as (_src, dst):
        dst.materials = ["LibMat"]
    bpy.ops.mesh.primitive_cube_add()
    bpy.context.active_object.data.materials.append(dst.materials[0])
    path = os.path.join(folder, "main.blend")
    bpy.ops.wm.save_as_mainfile(filepath=path)
    return path


def packed_zip(project, work):
    """The zip ``core/send.py`` would send for ``project``'s ``main.blend``, extracted into ``work/extracted``."""
    enable()  # read_factory_settings switched the add-on off
    open_blend(os.path.join(project, "main.blend"))
    sent = plan.build_plan(bpy.context)
    workdir = pack_child.make_workdir(sent.store_folder)
    out, report_path, log = pack_child.workdir_files(workdir)
    argv = pack_child.child_argv(sent.binary_path, sent.blend_path, sent.pack_script, out, report_path,
                                 sent.store_folder)
    expect(pack_child.run_child(argv, log, threading.Event()) == 0, "the packing child failed")
    report = pack_child.read_report(report_path)
    size = pack_child.check_output(out)
    facts = scene_facts.read(bpy.context)
    sequence = [e for e in report['leftover'] if os.path.basename(e['path']) == "frame_0001.png"]
    expect(len(sequence) == 1 and sequence[0]['sequence'] == 'image' and sequence[0]['raw'].startswith('//'),
           f"the sequence's leftover lacks its stored path or rule: {report['leftover']}")
    selection = zip_package.select(report['leftover'], sent.blend_path, sent.store_folder, size)
    expect(selection.use_zip, f"no zip was chosen; leftovers: {report['leftover']}")
    zip_path = os.path.join(work, "project.zip")
    zip_package.build(selection, out, size, zip_path)
    target = os.path.join(work, "extracted")
    with zipfile.ZipFile(zip_path) as archive:
        archive.extractall(target)
        names = archive.namelist()
    notes = {"unpackable": [[i.path, i.kind, i.reason] for i in facts.unpackable],
             "skipped": [str(x) for x in selection.skipped]}
    return target, selection.blend_arcname, names, report, notes


@CASES.case
def zip_finds_sequence_and_library_texture():
    """BA-ZIP-2: the extracted zip's .blend finds every frame of an image sequence and the library's texture."""
    work = os.path.join(FIXTURES, "zipcase")
    shutil.rmtree(work, ignore_errors=True)
    project = os.path.join(work, "project")
    os.makedirs(project)
    build_project(project)
    target, blend_name, names, report, notes = packed_zip(project, work)
    moved = project + "_moved"
    os.rename(project, moved)  # an absolute path back to the original folder must not count as found
    result = os.path.join(work, "verify.json")
    run = subprocess.run([bpy.app.binary_path, "--background", "--factory-startup", "--python-exit-code", "3",
                          "--python", os.path.join(HERE, "zip_verify.py"), "--",
                          os.path.join(target, blend_name), result, "3"],
                         capture_output=True, text=True, timeout=300, env=os.environ.copy())
    expect(run.returncode == 0, f"verify exit {run.returncode}: {(run.stdout + run.stderr)[-1500:]}")
    with open(result, encoding='utf-8') as handle:
        verified = json.load(handle)
    images = verified["images"]
    with open(os.path.join(os.path.dirname(RESULT), "zip_resolution.json"), 'w', encoding='utf-8') as handle:
        json.dump({"zip_entries": names, "leftover": report['leftover'], "notes": notes,
                   "libraries": verified["libraries"], "images": images}, handle, indent=1)
    sequence = [i for i in images if i["source"] == 'SEQUENCE']
    expect(len(sequence) == 1 and len(sequence[0]["paths"]) == 3, f"sequence images: {images}")
    missing = [p["path"] for i in sequence for p in i["paths"] if not p["exists"]]
    expect(not missing, f"sequence frames missing: {missing}; zip: {names}")
    texture = [i for i in images if i["name"].startswith("x.png")]
    expect(len(texture) == 1, f"the library's texture image is not in the extracted file: {images}")
    expect(texture[0]["packed"] or all(p["exists"] for p in texture[0]["paths"]),
           f"library texture missing: {texture}; zip: {names}")


@CASES.case
def numbered_strip_is_one_leftover():
    """BA-PK-1 step 3 / BA-ZIP-2: a sequencer image strip of a numbered sequence is one leftover (its first element,
    rule 'image', kind 'strip', stored relative); a sound strip gives none; the zip carries every frame."""
    work = os.path.join(FIXTURES, "stripcase")
    shutil.rmtree(work, ignore_errors=True)
    project = os.path.join(work, "project")
    os.makedirs(project)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for n in (1, 2, 3):
        write_png(os.path.join(project, "strip", f"s_{n:04d}.png"))
    scene = bpy.context.scene
    editor = scene.sequence_editor_create()
    strips = editor.strips if hasattr(editor, 'strips') else editor.sequences  # 4.4+ strips; 4.2 sequences
    strip = strips.new_image("Frames", os.path.join(project, "strip", "s_0001.png"), 1, 1)
    for n in (2, 3):
        strip.elements.append(f"s_{n:04d}.png")
    bpy.ops.wm.save_as_mainfile(filepath=os.path.join(project, "main.blend"))
    enable()
    open_blend(os.path.join(project, "main.blend"))
    sent = plan.build_plan(bpy.context)
    workdir = pack_child.make_workdir(sent.store_folder)
    out, report_path, log = pack_child.workdir_files(workdir)
    argv = pack_child.child_argv(sent.binary_path, sent.blend_path, sent.pack_script, out, report_path,
                                 sent.store_folder)
    expect(pack_child.run_child(argv, log, threading.Event()) == 0, "the packing child failed")
    report = pack_child.read_report(report_path)
    found = [e for e in report['leftover'] if e['kind'] == 'strip']
    expect(len(found) == 1 and os.path.basename(found[0]['path']) == "s_0001.png" and found[0]['sequence'] == 'image'
           and found[0]['raw'].startswith('//'), f"strip leftovers: {report['leftover']}")
    selection = zip_package.select(report['leftover'], sent.blend_path, sent.store_folder,
                                   pack_child.check_output(out))
    names = sorted(entry.arcname for entry in selection.entries)
    expect(names == ["strip/s_0001.png", "strip/s_0002.png", "strip/s_0003.png"], f"zip entries: {names}")


CASES.run(RESULT)
