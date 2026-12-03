# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Short answers to the spec's "Not verified" items from one probe report (Blender add-on spec, chunk 0).

Pure functions, no Blender: ``answers(report)`` maps each item number the
probe covers to one line; ``table(reports)`` lays the lines of several
reports side by side as Markdown. A report missing the data for an item
gets ``"no data (<key>)"`` for that item, never an exception. ``redact``
replaces the machine's folders in a report with labels before it is written.
"""

import re

ITEMS = ("1", "2", "3", "4", "5", "6", "8", "9", "10", "11", "12", "13", "14", "15", "16", "18")
UI_ITEMS = ("6", "10", "15")  # answered only by the windowed step (``--ui``)


def _root_pattern(root):
    text = str(root).rstrip("\\/")
    forms = sorted({text, text.replace("\\", "/"), text.replace("/", "\\")}, key=len, reverse=True)
    return re.compile("|".join(re.escape(f) for f in forms), re.IGNORECASE)


def redact(value, roots):
    """``value`` with each folder of ``roots`` (``{label: path}``) in its strings replaced by its label.

    Longer folders go first, so a build folder inside the work folder keeps
    its own label. Either separator matches, in any case. Keys, lists and
    nested objects are walked; other values are kept.
    """
    pairs = [(_root_pattern(root), label) for label, root in
             sorted(roots.items(), key=lambda kv: len(str(kv[1])), reverse=True) if len(str(root)) > 3]

    def walk(item):
        if isinstance(item, str):
            for pattern, label in pairs:
                item = pattern.sub(lambda _m, lab=label: lab, item)
            return item
        if isinstance(item, list):
            return [walk(x) for x in item]
        if isinstance(item, dict):
            return {walk(k): walk(v) for k, v in item.items()}
        return item
    return walk(value)


def _packed_kinds(pack):
    """``{kind: [packed?, ...]}`` after ``pack_all``, own (not linked) data-blocks only."""
    out = {}
    for entry in pack["after_pack_all"]["files"]:
        if entry["library"] is None and entry["kind"] != "library":
            label = entry["kind"] + ("/" + entry["source"] if entry.get("source") else "")
            label += "/seq" if entry.get("is_sequence") else ""
            label += "/missing" if entry.get("exists") is False else ""
            out.setdefault(label, []).append(entry["packed"])
    return out


def _kinds_text(kinds):
    def word(flags):
        return "packed" if all(flags) else "not packed" if not any(flags) else "partly"
    return ", ".join("%s %s" % (k, word(v)) for k, v in sorted(kinds.items()))


def item1(r):
    env, tls = r["api"]["tls_env"], r["api"]["tls"]
    reached = r["api"]["tls_target"]["requests_reached"]

    def one(x):
        return "%s %s" % (x.get("status", x.get("error", "?")), x.get("tls", ""))
    return "Python %s, %s; pinned GET by IP: %s; by name: %s; wrong pin sent: %s; requests reached Caddy: %d" % (
        env["python"], env["openssl"], one(tls["by_ip"]), one(tls["by_name"]), tls["wrong_pin"].get("sent"), reached)


def item2(r):
    api = r["api"]
    missing = sorted("%s: %s" % (k, ",".join(v["missing"])) for k, v in api["names"].items() if not v["ok"])
    versioned = "; ".join("%s lacks %s" % (k, ",".join(v["missing"]))
                          for k, v in sorted(api["versioned_names"].items()) if v["missing"])
    engines = ",".join(k for k, v in sorted(api["engines"].items()) if v)
    flags = [k for k, v in sorted(r["cli_flags"].items()) if not v]
    return "missing: %s; versioned: %s; engines: %s; feature_set: %s; CLI missing: %s" % (
        "; ".join(missing) or "none", versioned or "none", engines, api["cycles"]["feature_set"],
        ",".join(flags) or "none")


def item3(r):
    f = r["api"]["image_formats"]
    ml = f["MULTI_LAYER_IMAGE"]
    return "media_type %s; multilayer reads %s" % (
        "present" if f["media_type_present"] else "absent", ml.get("file_format", ml.get("set_OPEN_EXR_MULTILAYER")))


def gn_bake(r):
    """Item 4: the disk bake's files, whether ``pack_all`` packed it, and what the packed copy shows alone."""
    if tuple(r["api"]["version"][:2]) < (4, 3):
        return "n/a (bake packing came with 4.3)"
    bakes = [b for c in r["pack"]["extras"]["after_pack_all"]["disk_caches"] if c["kind"] == "gn_bake"
             for b in c["bakes"]]
    packed = bool(bakes) and all(b.get("bake_target") == "PACKED" for b in bakes)
    expect = r["extras"]["gn_bake_vertices"]
    seen = r["open"]["extras"]["gn_vertices"].get("GNBake")
    shown = {expect["baked"]: "the bake", expect["live"]: "the live tree"}.get(seen, "?")
    return "%d files written; %s; opened alone: %s vertices (%s)" % (
        len(r["extras"]["gn_bake_files"]), "packed" if packed else "NOT packed", seen, shown)


def item4(r):
    mixed, extras = r["pack"]["mixed"], r["pack"]["extras"]
    kinds = _packed_kinds(mixed)
    for key, flags in _packed_kinds(extras).items():
        kinds.setdefault(key, []).extend(flags)
    lib = [e["packed"] for e in mixed["after_pack_libraries"]["files"] if e["kind"] == "library"]
    linked = [e["packed"] for e in mixed["after_pack_libraries"]["files"] if e["library"] is not None]
    render = r["open"]["mixed"]["render"]
    return ("pack_all raises: %s; %s; GN bake: %s; pack_libraries: library %s, its own image %s; "
            "packed copy alone renders %s") % (
        bool(mixed["pack_all"]["error"]), _kinds_text(kinds), gn_bake(r),
        "packed" if all(lib) else "NOT packed", "packed" if linked and all(linked) else "not packed",
        render.get("pixels", render))


def item5(r):
    """For each disk cache: is it still in ``blend_paths`` after packing (``before -> after``)?"""
    parts = []
    for name in ("mixed", "extras"):
        pack = r["pack"][name]
        for cache in pack["disk_caches"]:
            before = cache_listed(cache, [p["path"] for p in pack["before"]["paths"]])
            after = cache_listed(cache, [p["path"] for p in pack["after_pack_libraries"]["paths"]])
            parts.append("%s %s -> %s" % (cache_label(cache), before, after))
    return "; ".join(parts)


def cache_label(cache):
    if cache["kind"] == "point_cache":
        return "point cache (%s)" % ("disk" if cache["use_disk_cache"] else "external")
    return {"fluid": "fluid cache", "gn_bake": "GN bake"}[cache["kind"]]


def _folder(cache):
    if cache["kind"] == "point_cache" and cache["use_disk_cache"]:
        return "blendcache_"
    raw = {"point_cache": cache.get("filepath"), "fluid": cache.get("cache_directory"),
           "gn_bake": cache.get("bake_directory")}[cache["kind"]] or ""
    return raw.replace("\\", "/").strip("/")


def cache_listed(cache, listed):
    """``listed``, ``listed as ''`` (a disk point cache that ``blend_paths`` gives as an empty string) or ``not listed``."""
    folder = _folder(cache)
    norm = [p.replace("\\", "/") for p in listed]
    if folder and any(folder in p for p in norm):
        return "listed"
    if cache["kind"] == "point_cache" and cache["use_disk_cache"] and "" in listed:
        return "listed as ''"
    return "not listed"


def item8(r):
    e = r["extension"]
    return "validate exit %s; install-file exit %s; enabled in --factory-startup: %s" % (
        e["validate_exit"], e["install_exit"], e["installed"].get("enabled"))


def item9(r):
    c = r["api"]["child"]
    return "child from binary_path %s: %s" % (c["binary_path"], "starts" if c["ok"] else "FAILS: %s" % c.get("error"))


def item11(r):
    p = r["api"]["names"]["func UILayout.progress"]
    return "progress(%s)" % ",".join(p.get("params", [])) if p["ok"] else "missing: %s" % p["missing"]


def item12(r):
    s = r["api"]["skip_save"]
    ui = s["ui_path_call"]
    return ("script call: 2nd call saw %s; UI-path call (undo=True): 2nd call saw %s, last properties %s, "
            "operator history %s") % (s["script_call"]["second_call_saw"], ui["second_call_saw"],
                                      ui["last_properties"], ui["operator_history"])


def item13(r):
    e = r["exit_codes"]
    return "raising script exits %s with --python-exit-code before --python, %s after" % (
        e["exit_code_before_python"], e["exit_code_after_python"])


def item14(r):
    i = r["extension"]["installed"]
    return "ADDON_PACKAGE %s -> %s; glue %s -> %s; prefs found by add-on name %s, by glue name %s" % (
        i["addon_package"], i["path_user_addon"].get("path", i["path_user_addon"].get("error")),
        i["glue_package"], i["path_user_glue"].get("error", "accepted"),
        i["prefs_with_addon_package"], i["prefs_with_glue_package"])


def item16(r):
    brush = r["pack"]["brush45"]["before"]["paths"]
    own = [p for p in brush if p["blender_own"]]
    lib_tex = [p["path"] for p in r["pack"]["mixed"]["after_pack_libraries"]["paths"] if p["path"].endswith("wood.png")]
    return "brush file: %d paths, %d under Blender's own folders (%d unique); linked texture after pack_libraries %s" % (
        len(brush), len(own), len({p["path"] for p in own}), "listed" if lib_tex else "NOT listed")


def item18(r):
    if "open_newer" not in r:
        return "n/a (newest version)"
    o = r["open_newer"]
    render, eevee = o.get("render", {}), o.get("eevee_render", {})
    engines = ", ".join("%s=%s" % (sc["name"], sc["engine"] or "''") for sc in o.get("scenes", []))
    engine_lines = [w for w in o.get("warnings", []) if "engine" in w.lower()]
    other = [w for w in o.get("warnings", []) if "engine" not in w.lower() and not w.startswith("Read blend:")]
    return ("opened %s-saved copy: exit %s; render %s; engines read %s; engine messages: %s; Eevee render: %s; "
            "other warnings: %s") % (
            o.get("saved_with"), o.get("exit"), render.get("pixels", render.get("error", o.get("error"))),
            engines or "none", "; ".join(engine_lines) or "none",
            eevee.get("pixels", eevee.get("error", eevee.get("skipped"))), "; ".join(other[:2]) or "none")


def item6(r):
    u = r["ui"]
    return "is_dirty after setting a WindowManager property: %s; value in saved bytes: %s; after reload: %r" % (
        u["item6_is_dirty_after_wm_property"], u["item6_value_in_saved_bytes"], u["item6_value_after_reload"])


def item10(r):
    u = r["ui"]
    return ("after a file load: persistent timer registered %s (%d ticks), plain timer registered %s; "
            "Properties areas tagged %d, draws after tag_redraw %d (idle %d)") % (
        u["item10_persistent_registered_after_load"], u["item10_persistent_ticks_after_load"],
        u["item10_plain_registered_after_load"], u["item10_properties_areas_tagged"],
        u["item10_draws_after_tag"], u["item10_idle_draws_between_ticks"])


def item15(r):
    u = r["ui"]
    return "switched the window to %s: is_dirty %s; a background child loads %s" % (
        u["item15_switched_to"], u["item15_is_dirty_after_switch"], u["item15_background_child_scene"])


ANSWERS = {"1": item1, "2": item2, "3": item3, "4": item4, "5": item5, "6": item6, "8": item8, "9": item9,
           "10": item10, "11": item11, "12": item12, "13": item13, "14": item14, "15": item15, "16": item16,
           "18": item18}


def answers(report):
    """``{item: one line}`` for every item in ``ITEMS``."""
    out = {}
    for item in ITEMS:
        if item in UI_ITEMS and "ui" not in report:
            out[item] = "not run (windowed step)"
            continue
        try:
            out[item] = ANSWERS[item](report)
        except (KeyError, TypeError, IndexError) as exc:
            out[item] = "no data (%s)" % exc
    return out


def table(reports):
    """A Markdown table: one row per item, one column per report (``label``)."""
    labels = [r["label"] for r in reports]
    lines = ["| Item | " + " | ".join(labels) + " |", "|---" * (len(labels) + 1) + "|"]
    for item in ITEMS:
        cells = [r["answers"].get(item, "").replace("|", "/") for r in reports]
        lines.append("| %s | %s |" % (item, " | ".join(cells)))
    return "\n".join(lines) + "\n"
