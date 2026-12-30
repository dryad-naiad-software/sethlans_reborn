# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What Blender needs before it offers an AMD card on Linux, and what of it is there (#827).

Blender finds AMD cards through ROCm's HIP library, which it loads at run time,
and that library opens ``/dev/kfd``. Without either, Blender lists no card and
says nothing about it. ``note`` names both needs and what this computer has.

The library is looked for, never loaded (loading it would start the GPU
runtime inside the worker): in ``/opt/rocm/lib``, in Blender's
``LD_LIBRARY_PATH``, in the system's library folders and by name in the
loader's cache. Only small, local reads; nothing here is kept or logged, and
the text holds no path of the user.
"""
import os
import re
from typing import Optional

from sethlans_worker_agent import env_cleanup

AMD_VENDOR_ID = 0x1002
KFD = '/dev/kfd'
_NAMES = frozenset({'libamdhip64.so.6', 'libamdhip64.so.7'})  # what Blender 4.5 asks for
_ANY_NAME = 'libamdhip64.so'
_IN_CACHE = re.compile(rb'libamdhip64\.so[.0-9]*(?=\0)')
_FOLDERS = ('opt/rocm/lib', 'lib', 'lib64', 'usr/lib', 'usr/lib64', 'lib/x86_64-linux-gnu', 'usr/lib/x86_64-linux-gnu')
_CACHE = 'etc/ld.so.cache'
_CACHE_CAP = 16 * 1024 * 1024

_LIBRARY_TEXT = {True: 'found here', False: 'not found here', None: 'maybe missing here'}


def _names_in(folder: str) -> set:
    try:
        return {name for name in os.listdir(folder) if name.startswith(_ANY_NAME)}
    except (OSError, ValueError):  # not there, not readable, or a bad path in the variable
        return set()


def _names_in_cache(path: str) -> Optional[set]:
    """The HIP library names the loader knows; ``None`` when its cache cannot be read."""
    try:
        with open(path, 'rb') as handle:
            return {name.decode('ascii') for name in _IN_CACHE.findall(handle.read(_CACHE_CAP))}
    except OSError:
        return None


def library_found(library_path: str = '', root: str = '/') -> Optional[bool]:
    """Whether Blender can find the HIP library; ``None`` when that cannot be told.

    That is without a loader cache to read, and when only another version of
    the library is there, which another Blender version may accept.
    """
    folders = [folder for folder in library_path.split(':') if folder.startswith('/')]
    folders += [os.path.join(root, *folder.split('/')) for folder in _FOLDERS]
    names = set().union(*map(_names_in, folders))
    cached = _names_in_cache(os.path.join(root, *_CACHE.split('/')))
    names |= cached or set()
    if names & _NAMES:
        return True
    return None if names or cached is None else False


def _kfd_text(path: str) -> str:
    if not os.path.exists(path):
        return 'the device is missing here'
    return 'works here' if os.access(path, os.R_OK | os.W_OK) else 'refused here'


def note() -> str:
    """The two needs and how this computer meets them, to put behind "not offered by Blender"."""
    library = library_found(env_cleanup.clean_env_for_blender().get('LD_LIBRARY_PATH', ''))
    return (f"Blender needs AMD's HIP library from ROCm ({_LIBRARY_TEXT[library]}) and access to {KFD}, "
            f"which the groups render and video give ({_kfd_text(KFD)})")
