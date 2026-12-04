# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Run the add-on probe on one or more Blender builds (Blender add-on spec, chunk 0).

Usage, from the repository root::

    python tools/blender_addon_probe/run_probe.py --caddy <caddy> --work temp/probe_work \\
        --out temp/probe_reports --blender <blender 4.2> --blender <blender 4.5> --blender <blender 5.x>

For each build it runs the steps of ``steps.py`` against a loopback Caddy
(``tls_target.py``) and writes ``<out>/report-<os label>-<version>.json``;
an older build also opens the newest build's packed ``mixed.blend`` (item
18). The machine's folders appear in the reports only as ``<blender>``,
``<work>``, ``<repo>`` and ``<home>``. ``<out>/summary-<os label>.md`` holds the answers side by side. Every
Blender run uses scratch user folders under ``--work``. ``--ui`` adds the
windowed step (``in_blender/probe_ui.py``) on a desktop; CI never passes it.
``--allow-gpu`` adds item 18's Eevee render, which needs the GPU; off by default.
"""

import argparse
import json
import os
import platform
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools.blender_addon_probe import blender_run as br  # noqa: E402
from tools.blender_addon_probe import report as rp  # noqa: E402
from tools.blender_addon_probe import steps  # noqa: E402
from tools.blender_addon_probe.tls_target import CaddyTarget  # noqa: E402

VERSION_RE = re.compile(r"Blender (\d+\.\d+\.\d+)")


def absolute_paths(args):
    """Make every path argument absolute against the current folder, before any child starts.

    Caddy starts with its own folder as ``cwd``, where a relative program path
    no longer resolves (PR #440 CI). ``abspath``, not ``resolve``: links are
    kept, so ``/snap/bin/blender`` still starts the snap.
    """
    args.caddy = Path(os.path.abspath(args.caddy))
    args.blender = [Path(os.path.abspath(b)) for b in args.blender]
    args.work, args.out = Path(os.path.abspath(args.work)), Path(os.path.abspath(args.out))
    return args


def blender_version(exe, env):
    """``"4.2.23"`` from ``blender --version``."""
    match = VERSION_RE.search(br.run(exe, ["--version"], env, timeout=120)["output"])
    if not match:
        raise SystemExit("cannot read the version of %s" % exe)
    return match.group(1)


def version_key(version):
    return tuple(int(x) for x in version.split("."))


def probe_build(exe, work, target, ui=False):
    """Every step for one build; returns the report and the packed copies."""
    step = steps.Step(exe, work)
    report = {"cli_flags": steps.cli_flags(step), "exit_codes": steps.exit_code_order(step),
              "extension": steps.extension(step), "api": steps.api(step, target)}
    fixtures = steps.copy_fixtures(step.work / "fixtures")
    extras_blend, report["extras"] = steps.extras(step)
    blends = {"packable": fixtures / "packable.blend", "mixed": fixtures / "mixed.blend",
              "brush45": fixtures / "brush45.blend", "extras": extras_blend}
    report["pack"], report["open"], packed = {}, {}, {}
    for name, blend in blends.items():
        if not blend.is_file():
            report["pack"][name] = {"error": "not built: %s" % blend.name}
            continue
        report["pack"][name], packed[name] = steps.pack(step, blend, name)
    for name, points in steps.PIXELS.items():
        if packed.get(name) is not None and packed[name].is_file():
            report["open"][name] = steps.open_alone(step, packed[name], name, points)
    if ui:
        report["ui"] = steps.ui(step)
    return report, packed, step


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--blender", action="append", required=True, type=Path)
    parser.add_argument("--caddy", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--ui", action="store_true", help="also run the windowed step (desktop only, never CI)")
    parser.add_argument("--allow-gpu", action="store_true",
                        help="item 18: also render the newest build's Eevee scene on the older builds (GPU)")
    parser.add_argument("--label", default="%s-%s" % (platform.system().lower(), platform.machine().lower()))
    args = absolute_paths(parser.parse_args(argv))
    work, out = args.work.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    env = br.scratch_env(work / "host")
    builds = sorted(((blender_version(b, env), b) for b in args.blender), key=lambda vb: version_key(vb[0]),
                    reverse=True)
    reports, newest_mixed = [], None
    with CaddyTarget(args.caddy, work / "tls", br.scratch_env(work / "caddy")) as target:
        for version, exe in builds:
            print("probing Blender %s (%s)" % (version, exe), flush=True)
            report, packed, step = probe_build(exe, work / version, target, args.ui)
            if newest_mixed is None:
                newest_mixed = (version, packed.get("mixed"))
            elif newest_mixed[1] is not None and newest_mixed[1].is_file():
                newer = steps.open_alone(step, newest_mixed[1], "newer-mixed", steps.PIXELS["mixed"],
                                         gpu_eevee=args.allow_gpu)
                newer["saved_with"] = newest_mixed[0]
                report["open_newer"] = newer
            report = rp.redact(report, {"<blender>": Path(exe).resolve().parent, "<work>": work,
                                        "<repo>": ROOT, "<home>": Path.home()})
            report.update(label="%s %s" % (args.label, version), os=args.label, blender=version,
                          python=platform.python_version())
            report["answers"] = rp.answers(report)
            path = out / ("report-%s-%s.json" % (args.label, version))
            path.write_text(json.dumps(report, indent=1, sort_keys=True), encoding="utf-8")
            reports.append(report)
    reports.sort(key=lambda r: version_key(r["blender"]))
    summary = rp.table(reports)
    (out / ("summary-%s.md" % args.label)).write_text(summary, encoding="utf-8")
    print(summary)


if __name__ == "__main__":
    main()
