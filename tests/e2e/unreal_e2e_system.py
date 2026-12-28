# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
What the real Unreal E2E expects of the operating system it runs on (#749).

The program names come from the worker's own system table and a running
program is told by the file name of its image (``image_names``): Linux cuts a
process name to 15 characters. Worker code is imported inside the functions,
because only an opted-in computer gets this far.
"""

import os
import sys
from pathlib import Path

SHARE_FOLDER_ENV = "SETHLANS_UNREAL_SHARE_FOLDER"  # the worker's own setting
# The folders UE keeps per user on Linux: ``UnixPlatformProcess.cpp:289-390``
# (settings, and Documents, which holds the user's ini files and start scripts).
# ``xdg-user-dir`` answers with the home itself where no Documents folder is set.
_LINUX_USER_FOLDERS = (".config/Epic", "Documents/Unreal Engine", "Documents/UnrealEngine",
                       "Unreal Engine", "UnrealEngine")


def is_windows():
    return sys.platform == "win32"


def user_dirs(environ=None, worker_home=None):
    """``{label: path}`` of the logged-in user's Unreal and Epic folders.

    ``worker_home``: the ``HOME`` of the test's worker. Away from Windows Unreal finds its folders through
    ``HOME``, so a start without the farm's own one writes there and not into the user's; its folders are added.
    """
    environ = os.environ if environ is None else environ
    if not is_windows():
        homes = {"~": environ.get("HOME", "")}
        if worker_home is not None:
            homes["worker HOME"] = worker_home
        return {f"{label}/{relpath}": Path(home, relpath)
                for label, home in homes.items() for relpath in _LINUX_USER_FOLDERS}
    local, roaming, home = (environ.get(name, "") for name in ("LOCALAPPDATA", "APPDATA", "USERPROFILE"))
    return {
        "LOCALAPPDATA/UnrealEngine": Path(local, "UnrealEngine"),
        "LOCALAPPDATA/Unreal Engine": Path(local, "Unreal Engine"),
        "APPDATA/Unreal Engine": Path(roaming, "Unreal Engine"),
        "Documents/Unreal Engine": Path(home, "Documents", "Unreal Engine"),
        "LOCALAPPDATA/Epic": Path(local, "Epic"),
        "LOCALAPPDATA/CrashReportClient": Path(local, "CrashReportClient"),
        "LOCALAPPDATA/UnrealBuildTool": Path(local, "UnrealBuildTool"),
    }


def system_summary():
    """The summary values every Unreal job reports on this system and no other."""
    if is_windows():
        return {"job_object": "ok"}
    # No Job Object; each start shows by its log and by the driver's figures which card it is on (#754).
    return {"job_object": "none", "card_proof": "log+memory"}


def editor_image():
    """The editor the farm starts, folded: the first in the system's list."""
    from sethlans_worker_agent.unreal_executor import system_table
    return system_table.current().editor_images[0].lower()


def zen_image():
    from sethlans_worker_agent.unreal_executor import system_table
    return system_table.current().zen_image.lower()


def farm_images():
    """The programs a farm job starts, folded."""
    from sethlans_worker_agent.unreal_executor import system_table
    return frozenset((editor_image(), zen_image(), system_table.current().shader_worker_image.lower(), trace_image()))


def trace_image():
    """The trace server; it is no program of the worker's, so the table does not name it."""
    return "unrealtraceserver.exe" if is_windows() else "unrealtraceserver"


def program_name(proc):
    """The folded file name of a process's image (``''`` when it cannot be read)."""
    from sethlans_worker_agent.unreal_executor import image_names
    return image_names.program_name(proc)


def share_file(share, relpath):
    """The path of a file of the share: below the UNC root on Windows, else below the folder that stands for it."""
    root = share if is_windows() else os.environ.get(SHARE_FOLDER_ENV, "").strip()
    return Path(root, *relpath.split("/"))
