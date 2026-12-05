# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Starting Blender for the add-on probe, never with the user's real Blender folders (chunk 0).

Every run gets an environment, with no inherited Blender folder override,
whose Blender user folder (``BLENDER_USER_RESOURCES``) and home folders (``HOME``, ``APPDATA``,
``LOCALAPPDATA``, the XDG folders) point into one scratch folder, so the
user's Blender settings, extensions and caches are never read or written.
"""

import json
import os
import subprocess
from pathlib import Path

HOME_VARS = ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_DATA_HOME",
             "XDG_CACHE_HOME")
BLENDER_FOLDER_VARS = ("BLENDER_USER_", "BLENDER_SYSTEM_")
TIMEOUT = 300  # seconds per Blender run; each probe step takes a few seconds


def scratch_env(scratch, base=None):
    """A copy of ``base`` (default ``os.environ``) with every user folder under ``scratch``.

    Every inherited ``BLENDER_USER_*`` and ``BLENDER_SYSTEM_*`` override
    (``BLENDER_USER_EXTENSIONS``, ``BLENDER_USER_CONFIG``, ...) is dropped
    first: Blender would honour it over ``BLENDER_USER_RESOURCES`` and read
    or write the real folder it names.
    """
    scratch = Path(scratch).resolve()
    env = {name: value for name, value in (os.environ if base is None else base).items()
           if not name.upper().startswith(BLENDER_FOLDER_VARS)}
    env["BLENDER_USER_RESOURCES"] = str(scratch / "blender_user")
    for name in HOME_VARS:
        env[name] = str(scratch / "home" / name.lower())
    for name in ("BLENDER_USER_RESOURCES",) + HOME_VARS:
        Path(env[name]).mkdir(parents=True, exist_ok=True)
    return env


def addon_env(scratch, base=None):
    """``scratch_env`` with Blender's user folder inside the home folder (``USERPROFILE`` on Windows, else ``HOME``).

    The Sethlans add-on keeps its token only in a folder inside the user's
    home (BA-NET-6), so a Blender that runs the installed add-on needs this
    layout.
    """
    env = scratch_env(scratch, base)
    home = env["USERPROFILE" if os.name == "nt" else "HOME"]
    env["BLENDER_USER_RESOURCES"] = str(Path(home) / "blender_user")
    Path(env["BLENDER_USER_RESOURCES"]).mkdir(parents=True, exist_ok=True)
    return env


def run(exe, args, env, cwd=None, timeout=TIMEOUT):
    """Run Blender; return ``{"exit", "output"}`` (all of stdout and stderr).

    A run that outlives ``timeout`` is killed (only that process) and has
    ``exit`` None.
    """
    argv = [str(exe)] + [str(a) for a in args]
    with subprocess.Popen(argv, env=env, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as proc:
        try:
            output, _ = proc.communicate(timeout=timeout)
            code = proc.returncode
        except subprocess.TimeoutExpired:
            proc.kill()
            output, _ = proc.communicate()
            code = None
    return {"exit": code, "output": output}


def run_script(exe, script, script_args, env, before=(), blend=None, timeout=TIMEOUT):
    """``blender --background --factory-startup [before] [blend] --python-exit-code 3 --python script -- args``."""
    args = ["--background", "--factory-startup", *before]
    if blend is not None:
        args.append(blend)
    args += ["--python-exit-code", "3", "--python", script, "--", *script_args]
    return run(exe, args, env, timeout=timeout)


def read_json(path, run_result):
    """The JSON a step wrote, or ``{"error": ...}`` with the end of Blender's output."""
    path = Path(path)
    if path.is_file():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            return {"error": "bad JSON: %s" % exc}
    return {"error": "no result (exit %s)" % run_result["exit"], "output": run_result["output"][-1500:]}


def warnings_in(output):
    """Lines of Blender's output that warn or report an error (``Warning:``, ``Error:``, ``newer``)."""
    keys = ("warning", "error", "newer", "cannot", "failed")
    return [line.strip() for line in output.splitlines() if any(k in line.lower() for k in keys)][:40]
