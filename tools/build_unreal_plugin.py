# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build the Sethlans Unreal plugin's binaries for this machine's platform (UP-BLD-3).

    python tools/build_unreal_plugin.py --work <dir> --out <dir> [--engine-root <path>] [--series 5.8] [--watch <path>]

Two clean ``RunUAT BuildPlugin`` builds from fresh scratch copies at the same paths (never from
``unreal_plugin/SethlansUnreal/``), each checked against ``unreal_plugin/toolchains.json``, a compare of the two
outputs and of their build zips, then the load test, with a write check around the whole run. The engine root is
``--engine-root``, else ``SETHLANS_UE58_ROOT``. Exit 0 built and checked, 1 a build, check or load test failed, 2
refused before anything ran. The last stdout line is one JSON summary. Needs the packages of
``worker/requirements.txt``.
"""
import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import traceback
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
for _path in (str(REPO / "worker"), str(REPO)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from sethlans_worker_agent.unreal_executor import user_state  # noqa: E402

from shared.unreal_plugin_digest import UPLUGIN_NAME, source_digest  # noqa: E402
from tools.unreal_plugin_builder import compare, info, load_test, procs, scratch, toolchains, uat, watch  # noqa: E402
from tools.unreal_plugin_builder.errors import BuildFailed, BuildRefused  # noqa: E402

PLUGIN_ROOT = REPO / "unreal_plugin"
PLUGIN_DIR = PLUGIN_ROOT / "SethlansUnreal"
TOOLCHAINS = PLUGIN_ROOT / "toolchains.json"
ENGINE_ROOT_ENV = "SETHLANS_UE58_ROOT"
DEFAULT_SERIES = "5.8"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "[::1]", "localhost"})


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--work", required=True, help="scratch folder: new or empty, no whitespace; kept (logs)")
    parser.add_argument("--out", required=True, help="folder for the build zip")
    parser.add_argument("--engine-root", help=f"the engine install (default: ${ENGINE_ROOT_ENV})")
    parser.add_argument("--series", default=DEFAULT_SERIES, help="engine series MAJOR.MINOR (default: %(default)s)")
    parser.add_argument("--watch", action="append", default=[], help="a folder to add to the write check (repeatable)")
    return parser.parse_args(argv)


def _prepare(opts) -> dict:
    """Every check that can refuse, then the work folder, the farm profile and the build environment."""
    try:
        return _prepare_checked(opts)
    except user_state.IsolationError as exc:  # nothing has run yet
        raise BuildRefused(f"the isolation environment is not safe: {exc}") from exc


def _prepare_checked(opts) -> dict:
    root = opts.engine_root or os.environ.get(ENGINE_ROOT_ENV)
    if not root:
        raise BuildRefused(f"no engine: pass --engine-root or set {ENGINE_ROOT_ENV}")
    if not toolchains.SERIES_RE.match(opts.series):
        raise BuildRefused(f"--series {opts.series!r} is not MAJOR.MINOR")
    platform = toolchains.host_platform()
    pin = toolchains.pinned(toolchains.load(TOOLCHAINS), opts.series, platform)
    engine_build = toolchains.check_engine(root, opts.series, pin)
    work = scratch.check_work_dir(opts.work, root, PLUGIN_ROOT)
    commit = info.git_commit(REPO, os.environ)
    digest = source_digest(PLUGIN_DIR)
    procs.refuse_if_running()
    cache_dir = work / "cache"
    cache_dir.mkdir(parents=True)
    profile = user_state.profile_dir(str(cache_dir))
    try:
        user_state.ensure_profile(profile)
    except OSError as exc:
        raise BuildRefused(f"cannot make the farm profile: {exc}") from exc
    if platform == "Win64":  # the known-folder probe is Windows-only
        folders = user_state.check_known_folders(profile)
        if not folders.ok:
            raise BuildRefused(f"known-folder check failed: {folders.reason}")
    uba = work / "uba"
    uba.mkdir()
    env = uat.build_env(profile, uba, platform)
    scratch.write_ubt_config(scratch.config_base(platform, env), uba)
    return {"root": root, "series": opts.series, "platform": platform, "pin": pin, "engine_build": engine_build,
            "work": work, "commit": commit, "digest": digest, "cache_dir": cache_dir, "env": env}


def _loopback(line) -> bool:
    """Whether the address of a ``Listening on <addr>:<port>`` line is a loopback one."""
    words = line.split("Listening on", 1)[1].split()
    token = words[0].lower() if words else ""
    if token.startswith("["):
        host = token[:token.find("]") + 1]
    else:
        host = token.rsplit(":", 1)[0] if token.count(":") == 1 else token
    return host in LOOPBACK_HOSTS


def _warn_uba(log_text, n):
    """UBA's server must not start: a ``Listening on`` line means the settings file was not read. On a loopback
    address that is a warning; on any other address it fails the build."""
    lines = [line.strip() for line in log_text.splitlines() if "Listening on" in line]
    outside = [line for line in lines if not _loopback(line)]
    if outside:
        raise BuildFailed(f"build {n} log shows UBA listening beyond loopback: {outside}")
    if lines:
        print(f"warning: build {n} log shows UBA listening (BuildConfiguration.xml not read?): {lines}",
              file=sys.stderr)


def _build(ctx, n) -> Path:
    """Build ``n``: ``build/`` deleted and copied afresh (same paths both times), a clean ``BuildPlugin``, the
    toolchain check of its log, then ``build/package`` moved to ``out<n>``."""
    work, pin = ctx["work"], ctx["pin"]
    src, package = scratch.fresh_build_folder(work, PLUGIN_DIR, ctx["digest"])
    log = work / f"uat{n}.log"
    result = uat.run_build(ctx["root"], ctx["platform"], src / UPLUGIN_NAME, package, pin.uat_args, ctx["env"], work,
                           log)
    if result.killed:
        print(f"killed leftover processes after build {n}: {list(result.killed)}", file=sys.stderr)
    if result.timed_out:
        raise BuildFailed(f"build {n} did not finish in {uat.BUILD_TIMEOUT_SECONDS} s {list(result.reasons)}")
    if result.code != 0:
        raise BuildFailed(f"build {n} exited with {result.code}; see {log}")
    text = log.read_text(encoding="utf-8", errors="replace")
    toolchains.check_toolchain(text, ctx["platform"], pin)
    _warn_uba(text, n)
    out = work / f"out{n}"
    shutil.move(str(package), str(out))
    return out


def _zips(ctx, out1, out2) -> bytes:
    """The shipped parts of both outputs must be equal, and both zipped with build 1's ``build-info.json`` bytes
    byte-equal. Returns build 1's zip."""
    platform, suffixes = ctx["platform"], ctx["pin"].debug_suffixes
    found = compare.diff(compare.shipped_manifest(out1, platform, suffixes),
                         compare.shipped_manifest(out2, platform, suffixes))
    files1, files2 = info.shipped_files(out1, platform, suffixes), info.shipped_files(out2, platform, suffixes)
    record = info.build_info(ctx["series"], ctx["engine_build"], platform, ctx["digest"], ctx["commit"], ctx["pin"],
                             files1)
    data = info.info_bytes(record)
    zip1 = info.build_zip(out1, data, files1)
    if any(found.values()) or zip1 != info.build_zip(out2, data, files2):
        found = found if any(found.values()) else compare.diff(compare.manifest(out1), compare.manifest(out2))
        (ctx["work"] / "compare.json").write_text(json.dumps(found, indent=1) + "\n", encoding="utf-8")
        raise BuildFailed(f"the two builds differ: {found}")
    return zip1


def _end_check():
    """BuildPlugin writes ``Config/FilterPlugin.ini`` into the folder it is given; that was never the repository's."""
    if (PLUGIN_DIR / "Config" / "FilterPlugin.ini").exists():
        raise BuildFailed(f"{PLUGIN_DIR / 'Config' / 'FilterPlugin.ini'} exists: a build ran on the repository folder")


def run(opts) -> dict:
    started = time.monotonic()
    ctx = _prepare(opts)
    guard = watch.Watch(ctx["platform"], ctx["root"], ctx["work"], opts.watch)
    guard.start()
    reasons = []
    try:
        out1, out2 = _build(ctx, 1), _build(ctx, 2)
        data = _zips(ctx, out1, out2)
        passed, why = load_test.run_load_test(ctx["root"], ctx["platform"], out1, ctx["work"], ctx["cache_dir"],
                                              ctx["digest"], ctx["env"], ctx["pin"].debug_suffixes)
        if not passed:
            reasons.append(f"load test failed: {why}")
    except BuildFailed as exc:
        reasons.append(str(exc))
    except Exception as exc:  # reported with the write check's result: one JSON summary, exit 1
        traceback.print_exc()
        reasons.append(f"{type(exc).__name__}: {exc}")
    finally:
        try:
            forbidden = guard.finish()  # always, whatever failed
        except BuildFailed as exc:  # the registry export failed: report it with the other reasons
            forbidden = [str(exc)]
        if forbidden:
            reasons.append(f"the run wrote outside its scratch folder: {forbidden}")
        try:
            _end_check()
        except BuildFailed as exc:
            reasons.append(str(exc))
    if reasons:
        raise BuildFailed("; ".join(reasons))
    target = Path(opts.out) / info.zip_name(ctx["series"], ctx["platform"], ctx["digest"])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return {"ok": True, "zip": str(target), "zip_sha256": hashlib.sha256(data).hexdigest(),
            "source_digest": ctx["digest"], "seconds": round(time.monotonic() - started, 1)}


def main(argv=None) -> int:
    started, code = time.monotonic(), 0
    try:
        summary = run(parse_args(argv))
    except BuildRefused as exc:
        code, summary = 2, {"ok": False, "error": f"refused: {exc}"}
    except BuildFailed as exc:
        code, summary = 1, {"ok": False, "error": str(exc)}
    if not summary["ok"]:
        print(summary["error"], file=sys.stderr)
        summary.setdefault("seconds", round(time.monotonic() - started, 1))
    print(json.dumps(summary))
    return code


if __name__ == "__main__":
    sys.exit(main())
