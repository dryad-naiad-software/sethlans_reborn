# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keeps the sounds of a sound job whole in memory, so none starts late (#844).

Runs in UE 5.8's embedded Python, loaded by the prep script from one fixed
file (``importlib.util.spec_from_file_location``, never through
``sys.path``) in mode ``prepare_audio``, before the preset and the sequence
are loaded. Data, not a worker module: it imports only ``unreal``, ``os``,
``shutil`` and ``time``.

Unreal keeps a sound in parts and loads them while it plays. A sound that
starts in the middle of its file begins 0.1 to 0.2 s late, as its part is not
there yet. With ``Force Inline`` the sound is one piece, there from the start.

``prepare(params, search, edits)`` sets it on every sound the search finds
(``sethlans_sound_search.py``) and saves the sound, only ever in the job's own
working copy of the project:

1. **Own file first.** The working copy's files are hard links to the
   unpacked project. Unreal's save clears the write protection of the file it
   replaces, and on Windows every name of a file shares its attributes, so the
   worker would find the unpacked project changed. ``own_file`` puts a copy in
   the link's place. An open file cannot be replaced on Windows, therefore
   nothing that loads sounds may run before this.
2. **Set without a notice** (``NEVER``): with one, Unreal gives the sound a new
   number and prepares it again in every job (``USoundWave``,
   ``CompressedDataGuid``). Without one the package does not count as changed,
   so the save must not ask for that (``False``).

A name Unreal does not have fails the job. A sound that cannot be prepared
(``left``, with a word for the reason) does not: it may start late, and the
worker warns.
"""
import os
import shutil
import time

import unreal

PROPERTY = "loading_behavior"
TIME_LIMIT_S = 300        # after this no further sound is begun
MAX_NAMED = 20            # sounds named in the result; all are counted
SPARE = "sethlans.tmp"    # no asset name, so Unreal does not list it


class WholeSoundsError(RuntimeError):
    """A preparation that cannot be made; the text is composed here: safe to report."""


def own_file(path, min_free):
    """Make ``path`` a file with no other name; ``""`` when it is one, else why not (``disk`` or ``copy``)."""
    spare, made = os.path.join(os.path.dirname(path), SPARE), False
    try:
        if os.stat(path).st_nlink == 1:
            return ""
        if shutil.disk_usage(os.path.dirname(path)).free - os.path.getsize(path) < min_free:
            return "disk"
        with open(path, "rb") as source, open(spare, "xb") as target:  # never an existing file: it could be a link
            made = True
            shutil.copyfileobj(source, target, 1024 * 1024)
        os.chmod(spare, os.stat(path).st_mode | 0o200)  # writable: Unreal does not save over a protected file
        os.replace(spare, path)
        made = False
        return "" if os.stat(path).st_nlink == 1 else "copy"
    except OSError as exc:
        unreal.log(f"[SethlansPrep] a sound's file could not be copied ({type(exc).__name__})")
        return "copy"
    finally:
        if made:
            try:
                os.unlink(spare)
            except OSError as exc:  # it goes with the working copy; until then it only costs this folder's sounds
                unreal.log(f"[SethlansPrep] a spare file stays ({type(exc).__name__})")


def keep_whole(package, path, min_free, edits):
    """``""`` when the sound is kept whole from now on, else the reason."""
    whole, quiet = unreal.SoundWaveLoadingBehavior.FORCE_INLINE, unreal.PropertyAccessChangeNotifyMode.NEVER
    reason = own_file(path, min_free)
    if reason:
        return reason
    try:
        wave = unreal.load_asset(package)
        if wave is None:
            return "load"
        if edits.prop(wave, PROPERTY) == whole:
            return ""
        wave.set_editor_property(PROPERTY, whole, quiet)
        if edits.prop(wave, PROPERTY) != whole:
            return "set"
        return "" if unreal.EditorAssetLibrary.save_loaded_asset(wave, False) is True else "save"
    except (AttributeError, edits.EditsError):  # a name this Unreal does not have
        raise
    except Exception as exc:
        unreal.log(f"[SethlansPrep] a sound could not be prepared ({type(exc).__name__})")
        return "save"


def prepare(params, search, edits):
    """The result's ``whole_sounds``."""
    begun = time.monotonic()
    deadline = begun + TIME_LIMIT_S
    roots = list(dict.fromkeys(params[key].split(".")[0] for key in ("sequence", "map")))
    found, outside, incomplete = search.sounds(roots, params["project_dir"], deadline)
    left, changed = [], 0
    for package, path in found:
        reason = "time" if time.monotonic() > deadline else keep_whole(package, path, params["min_free_bytes"], edits)
        if reason:
            left.append([package, reason])
        else:
            changed += 1
    left += [[package, "outside"] for package in outside]  # last, so they do not hide one of the project's own
    unreal.log(f"[SethlansPrep] {changed} sounds kept whole, {len(left)} not")
    return {"changed": changed, "left": left[:MAX_NAMED], "left_count": len(left), "incomplete": incomplete,
            "seconds": round(time.monotonic() - begun, 2)}
