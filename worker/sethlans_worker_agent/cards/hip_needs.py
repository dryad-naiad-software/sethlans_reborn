# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
What Blender needs before it offers an AMD card on Linux, and what of it is there (#827).

Blender finds AMD cards through ROCm's HIP library, which it loads at run time,
and that library opens ``/dev/kfd``. Without either, Blender lists no card and
says nothing about it. ``note`` names both needs and what this computer has.

The library is looked for, never loaded (loading it would start the GPU
runtime inside the worker): in ROCm's own folders, in Blender's
``LD_LIBRARY_PATH``, in the system's library folders and by name in the
loader's cache, under the names this Blender asks for. Only small, local
reads; nothing here is kept or logged, and the text holds no path of the user.
"""
import os
import re
from typing import Optional, Tuple

from sethlans_worker_agent import env_cleanup

AMD_VENDOR_ID = 0x1002
KFD = '/dev/kfd'
_PLAIN = 'libamdhip64.so'
_IN_CACHE = re.compile(rb'libamdhip64\.so[.0-9]*(?=\0)')
_FOLDERS = ('opt/rocm/lib', 'opt/rocm/hip/lib', 'lib', 'lib64', 'usr/lib', 'usr/lib64', 'lib/x86_64-linux-gnu',
            'usr/lib/x86_64-linux-gnu')
_CACHE = 'etc/ld.so.cache'
_CACHE_CAP = 16 * 1024 * 1024
# The library names each Blender asks for, by its first version; from the sources of its releases.
_NAMES_SINCE = (
    ((4, 2, 0), (f'{_PLAIN}.5', _PLAIN)),
    ((4, 2, 9), (f'{_PLAIN}.5',)),
    ((4, 3, 0), (f'{_PLAIN}.5', _PLAIN)),
    ((4, 4, 0), (f'{_PLAIN}.6',)),
    ((4, 5, 3), (f'{_PLAIN}.6', f'{_PLAIN}.7')),
    ((5, 0, 0), (f'{_PLAIN}.6', f'{_PLAIN}.7', _PLAIN)),
    ((6, 0, 0), ()),  # not known
)
_VERSION = re.compile(r'(\d+)\.(\d+)\.(\d+)')

_LIBRARY_TEXT = {True: 'found here', False: 'not found here', None: 'maybe missing here'}
_KFD_TEXT = {True: 'works here', False: 'refused here', None: 'the device is missing here'}


def library_names(blender_version: Optional[str]) -> Tuple[str, ...]:
    """The names this Blender asks the loader for; empty when they are not known."""
    match = _VERSION.match(blender_version or '')
    version = tuple(map(int, match.groups())) if match else (0, 0, 0)
    names = ()
    for since, these in _NAMES_SINCE:
        if version >= since:
            names = these
    return names


def _names_in_cache(path: str) -> Optional[set]:
    """The HIP library names the loader knows; ``None`` when its cache cannot be read."""
    try:
        with open(path, 'rb') as handle:
            return {name.decode('ascii') for name in _IN_CACHE.findall(handle.read(_CACHE_CAP))}
    except OSError:
        return None


def library_found(blender_version: Optional[str], library_path: str = '', root: str = '/') -> Optional[bool]:
    """Whether this Blender can find the HIP library; ``None`` when that cannot be told.

    That is for a Blender whose names are not known, and without a loader cache to read.
    """
    names = library_names(blender_version)
    if not names:
        return None
    folders = [folder for folder in library_path.split(':') if folder.startswith('/')]
    folders += [os.path.join(root, *folder.split('/')) for folder in _FOLDERS]
    if any(os.path.exists(os.path.join(folder, name)) for folder in folders for name in names):
        return True
    cached = _names_in_cache(os.path.join(root, *_CACHE.split('/')))
    return None if cached is None else not cached.isdisjoint(names)


def _kfd_works(path: str) -> Optional[bool]:
    """Whether this user can read and write the device; ``None`` when it is not there."""
    return os.access(path, os.R_OK | os.W_OK) if os.path.exists(path) else None


def note(blender_version: Optional[str]) -> str:
    """The two needs and how this computer meets them, to put behind "not offered by Blender"."""
    library = library_found(blender_version, env_cleanup.clean_env_for_blender().get('LD_LIBRARY_PATH', ''))
    kfd = _kfd_works(KFD)
    if library and kfd:
        return f"Blender's needs (ROCm's HIP library, {KFD}) are met here; the card may be too old for it"
    return (f"Blender needs AMD's HIP library from ROCm ({_LIBRARY_TEXT[library]}) and access to {KFD}, "
            f"which the groups render and video give ({_KFD_TEXT[kfd]})")
