# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender-side source that keeps the machine's name and path out of image metadata (UR-OW-7).

``STAMPS_SOURCE`` is pasted into ``GUARD_HELPER`` (``scene_guard_helper``) and
runs inside Blender. ``_sg_stamps_off`` works on the whole file:

* every F-curve of every action in ``bpy.data.actions`` (used by any ID, by
  NLA and meta strips, or by nothing) and every driver of every ID and of its
  embedded node tree is removed when its ``data_path`` holds
  ``use_stamp_hostname`` or ``use_stamp_filename``;
* such a control curve of an NLA strip (``strip.fcurves``, meta strips
  included) is muted, as that collection cannot remove curves;
* all of those are then read again, and a matching curve that is still there
  and not muted refuses the job;
* then both flags are set False in every scene.

Any other driver or F-curve is left alone, as it is part of the person's render.

The match is a substring on purpose. A path can reach the flags through a
pointer from another ID (``nodes["Render Layers"].scene.render.use_stamp_hostname``
on the compositor tree, ``["ptr"].render.use_stamp_hostname`` on an object,
``action["ptr"].render.use_stamp_hostname`` on an NLA strip), and
over-matching only removes curves about these two settings.

Removal (or muting) is needed because both flags are animatable: a keyframe or a
driver (a non-Python one runs even with ``--disable-autoexec``) turns them back
on at render time, also in the files of a compositor File Output node. The work
copy is throwaway, so editing its animation is fine.

A matching curve in linked library data, or one that cannot be removed or muted,
refuses the job (``RuntimeError``, "Scene check failed: ..."), naming only the
datablock.

F-curves live in ``action.layers[].strips[].channelbags[].fcurves`` (layered
actions, Blender 4.4 and later) or in ``action.fcurves`` (4.1, 4.2, and a
layered action with no layer yet). An action with neither shape refuses the job.

Verified names: ``RenderSettings.use_stamp_hostname`` and ``.use_stamp_filename``
on real bpy 4.5.8 and 5.2.2 and in Blender's RNA source (``rna_scene.cc``) for
4.1, 4.2 and main. Verified on real bpy 4.5.8 and 5.2.2
(``tests/e2e/test_blender_scene_guard.py``): ``bpy.data.bl_rna.properties``,
``bpy.data.actions``, ``ID.library``, ``ID.animation_data.drivers`` with
``.remove(fcurve)``, ``FCurve.data_path``, ``FCurve.mute``,
``Action.layers[].strips[].channelbags[].fcurves`` with ``.remove(fcurve)``,
``animation_data.nla_tracks[].strips[].fcurves``, and ``node_tree`` of an ID (the
compositor tree is a ``bpy.data.node_groups`` entry in 5.x, ``Scene.node_tree``
in 4.x). Present in the RNA of 4.5.8 and 5.2.2 but not run with a meta strip:
``NlaStrip.strips``. Read from the Blender manual and source only, not run:
``Action.fcurves`` with ``.remove`` (4.1, 4.2).
"""

STAMPS_SOURCE = r"""
_SG_STAMP_NAMES = ('use_stamp_hostname', 'use_stamp_filename')


def _sg_action_curves(action):
    # The F-curve collections of every shape this action has.
    if hasattr(action, 'layers'):
        for layer in action.layers:
            for strip in layer.strips:
                if not hasattr(strip, 'channelbags'):
                    raise RuntimeError("Scene check failed: action %s has a strip this check cannot read."
                                       % ascii(action.name))
                for bag in strip.channelbags:
                    yield bag.fcurves
        if len(action.layers) == 0 and hasattr(action, 'fcurves'):
            yield action.fcurves
    elif hasattr(action, 'fcurves'):
        yield action.fcurves
    else:
        raise RuntimeError("Scene check failed: action %s has no F-curves this check knows." % ascii(action.name))


def _sg_stamp_curves(curves):
    return [c for c in curves if any(name in c.data_path for name in _SG_STAMP_NAMES)]


def _sg_refusal(block):
    return RuntimeError("Scene check failed: %s %s animates the hostname or file name image stamp, and that "
                        "animation cannot be removed. Remove it in the file that holds it."
                        % (type(block).__name__, ascii(block.name)))


def _sg_silence(block, curves, removable):
    # Remove (or, where the collection cannot, mute) the curves on the stamp flags that ``block`` owns.
    found = _sg_stamp_curves(curves)
    if not found:
        return
    if block.library is not None:
        raise _sg_refusal(block)  # linked data is read-only
    try:
        for fcurve in found:
            if removable:
                curves.remove(fcurve)
            else:
                fcurve.mute = True
    except Exception:
        raise _sg_refusal(block)


def _sg_ids():
    for prop in bpy.data.bl_rna.properties:
        if prop.type == 'COLLECTION' and prop.identifier not in _SG_SKIP_COLLECTIONS:  # none of those animates
            for block in getattr(bpy.data, prop.identifier):
                if isinstance(block, bpy.types.ID):
                    yield block


def _sg_strips(strips):
    for strip in strips:
        yield strip
        yield from _sg_strips(strip.strips)  # a meta strip holds strips


def _sg_curve_collections():
    # (owning datablock, F-curve collection, whether it can remove) of every place that holds F-curves.
    for action in bpy.data.actions:
        for curves in _sg_action_curves(action):
            yield action, curves, True
    for block in _sg_ids():
        for owner in (block, getattr(block, 'node_tree', None)):  # an embedded tree has its own drivers
            data = getattr(owner, 'animation_data', None)
            if data is None:
                continue
            yield block, data.drivers, True
            for track in data.nla_tracks:
                for strip in _sg_strips(track.strips):
                    yield block, strip.fcurves, False


def _sg_stamps_off():
    for block, curves, removable in _sg_curve_collections():
        _sg_silence(block, curves, removable)
    for block, curves, _removable in _sg_curve_collections():  # a removal that did nothing must not pass
        if any(not c.mute for c in _sg_stamp_curves(curves)):
            raise _sg_refusal(block)
    for scene in bpy.data.scenes:
        scene.render.use_stamp_hostname = False  # no machine name in the image metadata
        scene.render.use_stamp_filename = False  # no work copy path (under the machine's user folder)
"""
