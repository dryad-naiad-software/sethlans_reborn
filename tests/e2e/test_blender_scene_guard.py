# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""The scene guard in real Blender, on the CPU (UR-SC-4).

Every case builds nothing on its own: ``blender_guard_build.py`` makes the
scenes once (a 32x32 Cycles scene each, one sample). The test then runs the
worker's own settings script with the guard, ``--factory-startup
--disable-autoexec`` and ``--python-exit-code``, as the executor does, and
checks the exit, the job error message and the files written:

* an image, a library and an Import node outside the work copy, an image that
  climbs out with ``//..`` and a library inside the work copy that links one
  outside (an indirect library) fail the job before the render, the message
  naming the item;
* the guard runs as a ``load_post`` handler registered before the ``.blend``,
  so a Geometry Nodes Import OBJ node of an outside file is refused before
  Blender evaluates the scene and tries to read it (the file is absent, so a
  read attempt would log "Cannot open file");
* an Import node whose path comes from a link fails;
* a File Output node is redirected into the job's own output folder (nothing
  is written beside the scene or at the folder it named), and a slot name
  that climbs fails the job;
* Blender's own startup scene with a text object and an empty material slot
  (collections hold ``None`` items) renders;
* a clean scene (its image inside, a packed image whose recorded path is
  outside, a plain File Output slot) renders and writes the PNG;
* Open Shading Language is off after the guard;
* the PNG's metadata has no ``Hostname`` or ``File`` entry (UR-OW-7), even when the scene's settings ask for them
  or a keyframe, an NLA strip or a driver keeps them on (also in a File Output node's files), whether the
  curve is on the scene, reaches it through a pointer from another ID or is an NLA strip's own curve;
* a stamp F-curve or driver in linked library data fails the job, naming only the datablock.

The Blender is ``SETHLANS_TEST_BLENDER`` (an executable), else the e2e
suite's cached build of the project's default version, unpacked once; the
test is skipped when neither exists (it never downloads).
"""

import os
import shutil
import socket
import tempfile
from pathlib import Path

import pytest
from PIL import Image

from sethlans_worker_agent import blender_failure, config, job_output, scene_guard_script, scene_precheck
from sethlans_worker_agent.platform_utils import get_executable_path_for_blender
from sethlans_worker_agent.render_script import generate_render_config_script
from sethlans_worker_agent.utils import file_operations
from shared.blender_sources import current_platform_id
from tests.e2e import blender_cache
from tools.blender_addon_probe import blender_run

BUILD = Path(__file__).resolve().parent / "blender_guard_build.py"
JOB_ID = 7
SETTINGS = {"render.resolution_x": 32, "render.resolution_y": 32}
TIMEOUT = 300

FAILS = {
    "image": "Image 'Img' filepath",
    "climb": "Image 'Img' filepath",
    "library": "Library",
    "nested": "Library",
    "import": "nodes['Import OBJ']",
    "import_eval": "nodes['Import OBJ']",
    "import_linked": "is linked",
    "file_output_slot": "not a plain file name",
}


def _unpacked_cached_blender(root):
    """The suite's cached build for this platform, installed with the worker's own extraction (zip, tar.xz, dmg)."""
    platform_id = current_platform_id()
    archives = sorted(blender_cache.CACHE_DIR.glob(f"*/blender-*-{platform_id}.*")) if platform_id else []
    archives = [path for path in archives if not path.name.endswith(".part")]
    if not archives:
        pytest.skip("no Blender: set SETHLANS_TEST_BLENDER or run the e2e suite once to fill its cache")
    root.mkdir(parents=True, exist_ok=True)
    installed = file_operations.extract_archive(str(archives[-1]), str(root))
    return Path(get_executable_path_for_blender(root, os.path.basename(installed)))


@pytest.fixture(scope="module")
def world():
    root = Path(tempfile.mkdtemp(prefix="sethlans_guard_"))
    try:
        configured = os.environ.get("SETHLANS_TEST_BLENDER")
        exe = Path(configured) if configured else _unpacked_cached_blender(root / "blender")
        env = blender_run.scratch_env(root / "scratch")
        work, outside = root / "work", root / "outside"
        built = blender_run.run_script(exe, str(BUILD), [str(work), str(outside)], env, timeout=TIMEOUT)
        assert built["exit"] == 0 and "GUARD SCENES BUILT" in built["output"], built["output"][-3000:]
        yield {"exe": exe, "env": env, "work": work, "outside": outside, "root": root}
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pytest.fixture
def run_case(world, monkeypatch):
    monkeypatch.setattr(config, "WORKER_OUTPUT_DIR", str(world["root"] / "output"))

    def run(case, guard=True, settings=SETTINGS, frames=("-f", "1")):
        folder = world["work"] / case
        job = {"id": JOB_ID, "scene_guard": guard, scene_guard_script.WORK_ROOT_KEY: str(folder)}
        script = folder / "settings.py"
        guard_args = scene_guard_script.guard_for(job)
        script.write_text(generate_render_config_script(
            JOB_ID, "CYCLES", "CPU", settings, scene_guard=guard_args), encoding="utf-8")
        before = []
        if guard_args:
            scene_guard_script.write_register_script(script, guard_args)
            before = blender_failure.python_script_args(scene_guard_script.register_path_for(script))
        out = job_output.job_output_dir(JOB_ID)
        shutil.rmtree(out, ignore_errors=True)
        args = ["--factory-startup", "--disable-autoexec", "-b", *before, str(folder / "scene.blend"),
                *blender_failure.python_script_args(script), "-o", os.path.join(out, "frame_####"), "-F", "PNG",
                *frames]
        result = blender_run.run(world["exe"], args, world["env"], cwd=str(folder), timeout=TIMEOUT)
        result["message"] = blender_failure.describe_blender_failure(result["exit"], result["output"])
        result["files"] = sorted(p.name for p in Path(out).glob("*")) if os.path.isdir(out) else []
        return result
    return run


@pytest.mark.parametrize("case, item", FAILS.items())
def test_a_path_outside_the_work_copy_fails_the_job_before_the_render(run_case, world, case, item):
    """UR-SC-4: the guard ends the run (its own exit code) and the message names the item; nothing is rendered."""
    if not (world["work"] / case).is_dir():
        pytest.skip("this Blender has no Import nodes")
    result = run_case(case)
    assert result["exit"] == blender_failure.SCENE_CHECK_EXIT_CODE, result["output"][-3000:]
    assert "Scene check failed" in result["message"] and item in result["message"], result["message"]
    assert case == "import_linked" or "starting with //" in result["message"]  # a path message says the fix
    assert result["files"] == []


def test_the_guard_runs_before_blender_evaluates_the_scene(run_case, world):
    """UR-SC-4: an outside Import OBJ node is refused with no read attempt (the file does not exist)."""
    if not (world["work"] / "import_eval").is_dir():
        pytest.skip("this Blender has no Import nodes")
    result = run_case("import_eval")
    assert result["exit"] == blender_failure.SCENE_CHECK_EXIT_CODE
    assert "Cannot open file" not in result["output"] and "OBJ Import" not in result["output"], result["output"]


def test_the_default_startup_scene_renders(run_case):
    """UR-SC-4: a scene saved from Blender's startup file (None items in collections) is not broken by the guard."""
    result = run_case("default")
    assert result["exit"] == 0, result["output"][-3000:]
    assert "frame_0001.png" in result["files"]


def test_a_clean_scene_still_renders(run_case, world):
    """UR-SC-4: an inside image, a packed image and a plain File Output slot pass; the render is written."""
    result = run_case("clean")
    assert result["exit"] == 0, result["output"][-3000:]
    assert "frame_0001.png" in result["files"] and len(result["files"]) == 2, result["files"]  # the node's file too
    assert not (world["work"] / "clean" / "renders").exists()  # its folder, inside the work copy, was redirected


def test_the_file_output_node_writes_into_the_jobs_folder(run_case, world):
    """UR-SC-4: a File Output node that names a folder outside is redirected, not refused; the effect is checked."""
    result = run_case("file_output")
    assert result["exit"] == 0, result["output"][-3000:]
    assert sorted(result["files"]) == ["file_output", "frame_0001.png"], result["files"]
    written = [p for p in (Path(job_output.job_output_dir(JOB_ID)) / "file_output").glob("*") if p.is_file()]
    assert written, "the node's file did not land in the job's file_output folder"  # the effect, not the call
    beside = sorted(p.name for p in (world["work"] / "file_output").iterdir())
    assert beside == ["scene.blend", "settings.py", "settings.py.guard.py"]
    assert sorted(p.name for p in world["outside"].iterdir()) == ["lib.blend", "outside.png"]


def test_without_the_guard_the_same_scene_renders(run_case):
    """UR-SC-4: an admin's job gets no guard (``scene_guard`` false), so a path outside is not refused."""
    result = run_case("image", guard=False)
    assert result["exit"] == 0, result["output"][-3000:]


def test_open_shading_language_is_off_with_the_guard(run_case, world):
    """UR-SC-4: ``cycles.shading_system`` is False in every scene once the guard has run."""
    folder = world["work"] / "clean"
    check = folder / "osl_check.py"
    check.write_text("import bpy\nbpy.context.scene.cycles.shading_system = True\n", encoding="utf-8")
    script = folder / "settings.py"
    script.write_text(generate_render_config_script(
        JOB_ID, "CYCLES", "CPU", SETTINGS,
        scene_guard=(str(folder), str(world["root"] / "output"))) + "\nprint('OSL', "
        "[s.cycles.shading_system for s in bpy.data.scenes])\n", encoding="utf-8")
    args = ["--factory-startup", "--disable-autoexec", "-b", str(folder / "scene.blend"),
            *blender_failure.python_script_args(check), *blender_failure.python_script_args(script)]
    result = blender_run.run(world["exe"], args, world["env"], cwd=str(folder), timeout=TIMEOUT)
    assert result["exit"] == 0 and "OSL [False]" in result["output"], result["output"][-3000:]


def _png_metadata(run_case, guard):
    """The PNG text chunks of a render whose scene (by its settings) asks for the hostname and file name stamps."""
    stamps = dict(SETTINGS, **{"render.use_stamp_hostname": True, "render.use_stamp_filename": True})
    result = run_case("clean", guard=guard, settings=stamps)
    assert result["exit"] == 0, result["output"][-3000:]
    with Image.open(Path(job_output.job_output_dir(JOB_ID)) / "frame_0001.png") as image:
        return dict(image.text)


def test_the_guard_keeps_the_machine_s_name_and_path_out_of_the_image_metadata(run_case):
    """UR-OW-7: with the stamps asked for, an unguarded render carries the ``Hostname`` and ``File`` entries
    (the control) and a guarded one has neither, nor the hostname or a ``.blend`` path in any value."""
    control = _png_metadata(run_case, guard=False)
    assert {"Hostname", "File"} <= set(control), sorted(control)
    guarded = _png_metadata(run_case, guard=True)
    assert not {"Hostname", "File"} & set(guarded), sorted(guarded)
    host = socket.gethostname().lower()
    for key, value in guarded.items():
        assert host not in str(value).lower(), f"the PNG entry {key!r} holds the machine's name"
        assert ".blend" not in str(value).lower(), f"the PNG entry {key!r} holds a .blend path"


def _stamped_pngs(run_case, world, case, guard):
    """``{file name: (PNG text keys, raw bytes)}`` of the main images and the File Output node's files of a render
    (one frame; ``stamp_strip`` renders its two-frame animation).

    A guarded job's node writes into ``<job output>/file_output/``; an unguarded one where the scene says
    (``<work copy>/renders/``).
    """
    shutil.rmtree(world["work"] / case / "renders", ignore_errors=True)
    frames = 2 if case == "stamp_strip" else 1
    result = run_case(case, guard=guard, frames=("-a",) if frames == 2 else ("-f", "1"))
    assert result["exit"] == 0, result["output"][-3000:]
    out = Path(job_output.job_output_dir(JOB_ID))
    node_folder = out / "file_output" if guard else world["work"] / case / "renders"
    found = {}
    for path in [*sorted(out.glob("*.png")), *sorted(node_folder.glob("*.png"))]:
        with Image.open(path) as image:
            found[path.name] = (set(image.text), path.read_bytes())
    count = len(found)  # never assert on ``found`` itself: a failure would print the raw bytes
    assert count == 2 * frames, f"PNG files written: {sorted(found)}"  # each frame's main image and node file
    return found


@pytest.mark.parametrize("case", ["stamp_keys", "stamp_nla", "stamp_driver", "stamp_tree_driver",
                                  "stamp_object_keys", "stamp_strip"])
def test_animated_stamps_are_removed_so_no_hostname_or_path_reaches_any_image(run_case, world, case):
    """UR-OW-7: a keyframe, driver or strip curve on the stamp flags would turn them back on at render time, in the main
    image and in a File Output node's files; the guard stops them. An unguarded control carries the keys."""
    control = _stamped_pngs(run_case, world, case, guard=False)
    for name, (keys, _raw) in control.items():
        assert {"Hostname", "File"} <= keys, f"{name}: {sorted(keys)}"  # the bypass is real without the guard
    host = socket.gethostname().lower().encode()
    for name, (keys, raw) in _stamped_pngs(run_case, world, case, guard=True).items():
        assert not {"Hostname", "File"} & keys, f"{name}: {sorted(keys)}"
        assert host not in raw.lower(), f"{name} holds the machine's name"
        assert b".blend" not in raw.lower(), f"{name} holds a .blend path"
        if case == "stamp_driver" and name == "frame_0001.png":  # the unrelated driver survives (main image only)
            assert "Lens" in keys, f"{name}: the unrelated driver was removed: {sorted(keys)}"


@pytest.mark.parametrize("case, item", [("linked_action", "Action 'StampAction'"), ("linked_driver", "Object 'Driven'")])
def test_stamp_animation_in_linked_data_refuses_the_job(run_case, world, case, item):
    """UR-OW-7: linked animation is read-only, so the job fails; the message names the datablock and no path."""
    result = run_case(case)
    assert result["exit"] == blender_failure.SCENE_CHECK_EXIT_CODE, result["output"][-3000:]
    message = result["message"]
    assert "Scene check failed" in message and item in message, message
    assert str(world["work"]) not in message and ".blend" not in message, message
    assert result["files"] == []


def test_the_linked_action_would_stamp_the_image_without_the_guard(run_case, world):
    """UR-OW-7: the control of the linked case: unguarded, the linked keyframes put both entries in the images."""
    for name, (keys, _raw) in _stamped_pngs(run_case, world, "linked_action", guard=False).items():
        assert {"Hostname", "File"} <= keys, f"{name}: {sorted(keys)}"


def test_a_renamed_library_is_followed_and_refused_before_blender_starts(world):
    """UR-SC-4: the pre-check follows library links by content, so ``lib_a.dat`` (loaded by Blender) is read
    and its outside library refuses the job, with no Blender run (so no "Read library" of the outside file)."""
    folder = world["work"] / "renamed"
    message = scene_precheck.check(str(folder), str(folder / "scene.blend"))
    assert "lib_a.dat" in message and "library" in message and "starting with //" in message, message


@pytest.mark.parametrize("case", ["default", "clean", "file_output"])
def test_the_pre_check_passes_a_clean_scene(world, case):
    """UR-SC-4: real Blender files (4.x and 5.x headers) are read and found clean."""
    folder = world["work"] / case
    assert scene_precheck.check(str(folder), str(folder / "scene.blend")) is None
