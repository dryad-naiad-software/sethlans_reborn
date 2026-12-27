# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Which of Unreal's programs a running process is.

A program is told by the file name of its image, not by the name the system
gives: Linux cuts that to 15 characters (``ShaderCompileWorker`` has 19) and
a program may set it to anything.

The names are the running system's (``system_table``). On a system without a
record no program is one of Unreal's.
"""
import os
import re

import psutil

from sethlans_worker_agent.unreal_executor import system_table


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


def is_editor(name: str) -> bool:
    record = system_table.find()
    return record is not None and name in {image.lower() for image in record.editor_images}


def is_shader_worker(name: str) -> bool:
    record = system_table.find()
    return record is not None and name == record.shader_worker_image.lower()


def is_crash_reporter(name: str) -> bool:
    """``CrashReportClient`` or ``CrashReportClientEditor``, with the ending programs have on this system."""
    record = system_table.find()
    if record is None:
        return False
    ending = os.path.splitext(record.editor_images[0])[1].lower()
    return name.startswith(record.crash_reporter_prefix.lower()) and os.path.splitext(name)[1] == ending


def is_zen(name: str) -> bool:
    record = system_table.find()
    return record is not None and name == record.zen_image.lower()
