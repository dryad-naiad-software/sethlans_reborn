# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The ``bpy`` names of the add-on spec's "Verified External API Names" table (chunk 0, item 2).

Runs in Blender's Python (3.11 and newer). Each check is a plain tuple, so
the list reads like the spec's table:

- ``("attr", "bpy.app", [names])``: ``hasattr`` on a module or object;
- ``("rna", "Image", [names])``: RNA properties of ``bpy.types.<type>``;
- ``("enum", "Image", "source", [items])``: items of a static RNA enum;
- ``("func", "UILayout", "progress", [params])``: an RNA function and its parameters;
- ``("op", "file.pack_all", [params])``: an operator and its RNA properties.

``check_all()`` returns ``{"<kind> <path>": {"ok": bool, "missing": [...], ...}}``.
"""

import bpy

CHECKS = [
    ("attr", "bpy.app", ["online_access", "online_access_override", "binary_path", "version", "version_string"]),
    ("attr", "bpy.app.timers", ["register", "unregister", "is_registered"]),
    ("attr", "bpy.utils", ["extension_path_user", "blend_paths", "resource_path"]),
    ("attr", "bpy.path", ["abspath"]),
    ("attr", "bpy.data", ["is_saved", "is_dirty", "filepath"]),
    ("op", "file.pack_all", []),
    ("op", "file.pack_libraries", []),
    ("op", "wm.url_open", ["url"]),
    ("op", "wm.save_as_mainfile", ["filepath", "copy", "compress", "relative_remap"]),
    ("func", "UILayout", "progress", ["text", "factor", "type"]),
    ("func", "WindowManager", "invoke_props_dialog", []),
    ("func", "WindowManager", "progress_begin", []),
    ("func", "WindowManager", "progress_update", []),
    ("func", "WindowManager", "progress_end", []),
    ("func", "WindowManager", "operator_properties_last", []),
    ("rna", "Image", ["filepath", "packed_file", "packed_files", "source", "tiles"]),
    ("enum", "Image", "source", ["FILE", "SEQUENCE", "MOVIE", "GENERATED", "VIEWER", "TILED"]),
    ("rna", "UDIMTile", ["number"]),
    ("rna", "Library", ["filepath", "packed_file"]),
    ("rna", "Sound", ["filepath", "packed_file"]),
    ("rna", "VectorFont", ["filepath", "packed_file"]),
    ("rna", "Volume", ["filepath", "packed_file", "is_sequence"]),
    ("rna", "MovieClip", ["filepath", "source"]),
    ("enum", "MovieClip", "source", ["SEQUENCE", "MOVIE"]),
    ("rna", "CacheFile", ["filepath", "is_sequence"]),
    ("rna", "ID", ["library"]),
    ("rna", "PointCache", ["use_disk_cache", "use_external", "filepath"]),
    ("rna", "FluidDomainSettings", ["cache_directory"]),
    ("rna", "NodesModifier", ["bake_directory", "bakes"]),
    ("rna", "NodesModifierBake", ["directory"]),
    ("rna", "Scene", ["frame_start", "frame_end", "frame_step", "frame_current", "camera", "render", "use_nodes"]),
    ("rna", "RenderSettings", ["engine", "filepath"]),
    ("rna", "ImageFormatSettings", ["file_format", "quality", "color_depth"]),
    ("enum", "ImageFormatSettings", "file_format",
     ["PNG", "JPEG", "OPEN_EXR", "OPEN_EXR_MULTILAYER", "TIFF", "BMP", "HDR", "TARGA", "FFMPEG"]),
    ("attr", "bpy.types", ["CompositorNodeOutputFile"]),
]

# Names the spec expects to differ by version: reported as found or not, never as a failure.
VERSIONED = [
    ("rna", "Scene", ["node_tree", "compositing_node_group"]),
    ("rna", "ImageFormatSettings", ["media_type"]),
    ("rna", "CompositorNodeOutputFile", ["base_path", "directory", "file_name"]),
    ("rna", "NodesModifierBake", ["bake_target"]),  # new in 4.3
]


def _resolve(path):
    obj = bpy
    for part in path.split(".")[1:]:
        obj = getattr(obj, part)
    return obj


def _rna(type_name):
    return getattr(bpy.types, type_name).bl_rna


def _attr(path, names):
    obj = _resolve(path)
    return {"missing": [n for n in names if not hasattr(obj, n)]}


def _rna_props(type_name, names):
    props = _rna(type_name).properties
    return {"missing": [n for n in names if n not in props]}


def _enum(type_name, prop, items):
    found = [i.identifier for i in _rna(type_name).properties[prop].enum_items]
    return {"missing": [i for i in items if i not in found], "items": found}


def _func(type_name, func, params):
    funcs = _rna(type_name).functions
    if func not in funcs:
        return {"missing": [func]}
    found = [p.identifier for p in funcs[func].parameters]
    return {"missing": [p for p in params if p not in found], "params": found}


def _op(path, params):
    module, name = path.split(".")
    op = getattr(getattr(bpy.ops, module), name)
    try:
        found = [p.identifier for p in op.get_rna_type().properties]
    except KeyError:
        return {"missing": [path]}
    return {"missing": [p for p in params if p not in found]}


RUNNERS = {"attr": _attr, "rna": _rna_props, "enum": _enum, "func": _func, "op": _op}


def run_check(check):
    """One check's result; a lookup error counts as everything missing."""
    kind, args = check[0], check[1:]
    try:
        result = RUNNERS[kind](*args)
    except (AttributeError, KeyError) as exc:
        result = {"missing": list(args[-1]), "error": "%s: %s" % (type(exc).__name__, exc)}
    result["ok"] = not result["missing"]
    return result


def check_all(checks=CHECKS):
    """``{"<kind> <type or path>[.<member>]": result}`` for every check."""
    out = {}
    for check in checks:
        key = " ".join([check[0], ".".join(str(a) for a in check[1:-1])])
        out[key] = run_check(check)
    return out


def engines():
    """Which ``RenderSettings.engine`` values a scene accepts (the enum is dynamic)."""
    scene = bpy.context.scene
    keep, accepted = scene.render.engine, {}
    for name in ("CYCLES", "BLENDER_EEVEE", "BLENDER_EEVEE_NEXT", "BLENDER_WORKBENCH"):
        try:
            scene.render.engine = name
            accepted[name] = True
        except TypeError:
            accepted[name] = False
    scene.render.engine = keep
    return accepted


def cycles_names():
    """Cycles scene settings of PF-W10 and BA-UP-4 (the add-on reads them by value)."""
    props = bpy.context.scene.cycles.bl_rna.properties
    found = {n: n in props for n in ("device", "feature_set", "shading_system", "denoiser", "use_denoising")}
    if found["device"]:
        found["device_items"] = [i.identifier for i in props["device"].enum_items]
    if found["feature_set"]:
        found["feature_set_items"] = [i.identifier for i in props["feature_set"].enum_items]
    return found
