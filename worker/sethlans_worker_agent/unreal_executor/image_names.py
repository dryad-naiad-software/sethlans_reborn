# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The names Unreal's programs have in a process list.

A program is told by the file name of its image, not by the name the system
gives: Linux cuts that to 15 characters (``ShaderCompileWorker`` has 19) and
a program may set it to anything.

Sources, UE 5.8.4: the file names in ``Engine/Binaries`` of the installed
engine for Windows and for Linux. ``LINUX`` is also used on macOS, where
programs have no ending either; Unreal is not offered there.
"""
import os
import re
import sys
from typing import NamedTuple, Tuple

import psutil


class ImageNames(NamedTuple):
    editor_images: Tuple[str, ...]
    shader_worker_image: str
    crash_reporter_prefix: str
    zen_image: str


WINDOWS = ImageNames(('UnrealEditor-Cmd.exe', 'UnrealEditor.exe'), 'ShaderCompileWorker.exe', 'CrashReportClient',
                     'zenserver.exe')
LINUX = ImageNames(('UnrealEditor-Cmd', 'UnrealEditor'), 'ShaderCompileWorker', 'CrashReportClient', 'zenserver')


def current() -> ImageNames:
    """The names on the running system."""
    return WINDOWS if sys.platform == 'win32' else LINUX


def program_name(proc) -> str:
    """The file name of ``proc``'s image, lower case; its process name where the image cannot be read, else ''."""
    try:
        name = re.split(r'[\\/]', proc.exe() or '')[-1]
    except (psutil.Error, OSError):
        name = ''
    try:
        return (name or proc.name()).lower()
    except (psutil.Error, OSError):
        return ''


def is_editor(name: str, names: ImageNames) -> bool:
    return name in {image.lower() for image in names.editor_images}


def is_shader_worker(name: str, names: ImageNames) -> bool:
    return name == names.shader_worker_image.lower()


def is_crash_reporter(name: str, names: ImageNames) -> bool:
    """``CrashReportClient`` or ``CrashReportClientEditor``, with the ending programs have on this system."""
    ending = os.path.splitext(names.editor_images[0])[1].lower()
    return name.startswith(names.crash_reporter_prefix.lower()) and os.path.splitext(name)[1] == ending
