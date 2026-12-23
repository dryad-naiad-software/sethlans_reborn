# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The image stamp scenes of the scene guard test (UR-OW-7), built inside Blender by ``blender_guard_build.py``.

* ``stamp_keys``: the hostname and file name stamps on, keyframed, plus a File Output node (every stamp
  case has one);
* ``stamp_driver``: the same stamps on through AVERAGE drivers, plus an unrelated driver
  (``render.use_stamp_lens`` on, so a ``Lens`` metadata entry appears) that must survive;
* ``stamp_nla``: the same stamps on through keyframes pushed down to an NLA strip (no active action);
* ``stamp_tree_driver``: the stamps on through drivers of the compositor node tree, whose path goes through
  the Render Layers node's scene pointer;
* ``stamp_object_keys``: the same through F-curves of the camera object's action, whose path goes through an
  ID property that points to the scene;
* ``stamp_strip``: the same through the control curves of an NLA strip (influence and strip time), whose path
  goes through an ID property of the strip's action; two frames;
* ``linked_action``: a scene action with stamp keyframes, linked from a library inside the work copy;
* ``linked_driver``: an object linked from such a library that has a driver naming a stamp flag.
"""

import bpy
from blender_guard_common import WORK, file_output, relative_save, reset, save


def add_driver(scene, path, prop, owner=None):
    """An AVERAGE driver on ``owner``'s (default the scene's) ``path`` that reads the scene's own ``prop``."""
    curve = (owner or scene).driver_add(path)
    driver = curve.driver
    driver.type = "AVERAGE"
    var = driver.variables.new()
    var.type = "SINGLE_PROP"
    var.targets[0].id_type = "SCENE"
    var.targets[0].id = scene
    var.targets[0].data_path = prop
    return curve


def add_keys(owner, path):
    """A key of value 1 on any path text, in ``owner``'s action (``keyframe_insert`` refuses a path to another ID)."""
    data = owner.animation_data_create()
    if data.action is None:
        data.action = bpy.data.actions.new("Keys")
    action = data.action
    if hasattr(action, "fcurve_ensure_for_datablock"):  # 4.4 and later
        curve = action.fcurve_ensure_for_datablock(owner, path)
    else:
        curve = action.fcurves.new(path)
    curve.keyframe_points.insert(1, 1.0)


def stamps(scene, mode):
    """Both stamps on, kept on by keyframes, drivers or keyframes in an NLA strip (UR-OW-7), and a File Output node."""
    driven = mode == "driver"
    for name in ("use_stamp_hostname", "use_stamp_filename"):
        path = "render." + name
        setattr(scene.render, name, True)
        if driven:
            add_driver(scene, path, "frame_current")  # 1, so the flag is on
        else:
            scene.keyframe_insert(data_path=path, frame=1)
    if driven:  # an unrelated driver that must survive the guard: it turns the Lens metadata entry on
        add_driver(scene, "render.use_stamp_lens", "frame_current")
    if mode == "nla":
        data = scene.animation_data
        data.nla_tracks.new().strips.new("Stamps", 1, data.action)
        data.action = None
    file_output(scene, "//renders/", "plain_name")


def pointer_stamps(scene, holder):
    """Both stamps on through another ID (UR-OW-7): compositor tree drivers, or camera object keyframes.

    ``driver_add`` refuses a path that reaches another ID, but ``FCurve.data_path`` can be written afterwards.
    """
    node = file_output(scene, "//renders/", "plain_name")
    for name in ("use_stamp_hostname", "use_stamp_filename"):
        setattr(scene.render, name, False)  # only the curve turns it on
        if holder == "object":
            scene.camera["ptr"] = scene
            add_keys(scene.camera, '["ptr"].render.' + name)
        else:
            tree = node.id_data
            layers = next(n.name for n in tree.nodes if n.type == "R_LAYERS")
            tree["on_" + name] = 1.0
            curve = add_driver(scene, '["on_%s"]' % name, "frame_current", tree)
            curve.data_path = 'nodes["%s"].scene.render.%s' % (layers, name)


def strip_stamps(scene):
    """Both stamps on through an NLA strip's own control curves (UR-OW-7), over two frames."""
    scene.camera.keyframe_insert("location", frame=1)
    data = scene.camera.animation_data
    action = data.action
    action["ptr"] = scene
    data.action = None
    strip = data.nla_tracks.new().strips.new("Move", 1, action)
    strip.use_animated_influence = strip.use_animated_time = True  # one control curve each
    for curve, name in zip(strip.fcurves, ("use_stamp_hostname", "use_stamp_filename")):
        setattr(scene.render, name, False)
        if not curve.keyframe_points:
            curve.keyframe_points.insert(1, 1.0)
        for point in curve.keyframe_points:
            point.co.y = 1.0
        curve.data_path = 'action["ptr"].render.' + name
    scene.frame_end = 2
    file_output(scene, "//renders/", "plain_name")


def linked(case, kind):
    """A scene that links, from a library inside its work copy, a stamp F-curve or driver (UR-OW-7)."""
    folder = WORK / case
    folder.mkdir(parents=True, exist_ok=True)
    scene = reset()
    if kind == "action":
        for name in ("use_stamp_hostname", "use_stamp_filename"):
            add_keys(scene, "render." + name)
        block = scene.animation_data.action
        block.name = "StampAction"
    else:
        block = bpy.data.objects.new("Driven", None)
        block["on"] = 1.0
        add_driver(scene, '["on"]', "frame_current", block).data_path = "render.use_stamp_hostname"
    bpy.data.libraries.write(str(folder / "lib.blend"), {block}, fake_user=True)
    scene = reset()
    with bpy.data.libraries.load(str(folder / "lib.blend"), link=True, relative=False) as (src, dst):
        if kind == "action":
            dst.actions = list(src.actions)
        else:
            dst.objects = ["Driven"]
    if kind == "action":
        data = scene.animation_data_create()
        data.action = dst.actions[0]
        if hasattr(data, "action_slot"):
            data.action_slot = dst.actions[0].slots[0]
    else:
        scene.collection.objects.link(dst.objects[0])
    file_output(scene, "//renders/", "plain_name")
    relative_save(folder / "scene.blend")


def build_stamp_scenes():
    """Every stamp case, each in its own folder."""
    stamps(reset(), "keys")
    save("stamp_keys")

    stamps(reset(), "driver")
    save("stamp_driver")

    stamps(reset(), "nla")
    save("stamp_nla")

    pointer_stamps(reset(), "tree")
    save("stamp_tree_driver")

    pointer_stamps(reset(), "object")
    save("stamp_object_keys")

    strip_stamps(reset())
    save("stamp_strip")

    linked("linked_action", "action")
    linked("linked_driver", "driver")
