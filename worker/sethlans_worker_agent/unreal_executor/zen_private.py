# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Farm-private Zen/DDC on its own port (Unreal foundation FR-UE-26).

Every farm UE launch passes ``zen_flags(CACHE_DIR, ZEN_PORT)``::

    -ZenDataPath=<CACHE_DIR>\\zen\\data
    -LocalDataCachePath=<CACHE_DIR>\\zen\\fs
    -SharedDataCachePath=None
    -ini:Engine:[Zen.AutoLaunch]:DesiredPort=<port>,[Zen.AutoLaunch]:RemoteNetworkService=None

``-ZenDataPath=`` outranks every env, registry and ini data path
(``ZenServerInterface.cpp DetermineDataPath``, S2).

**Shared DDC, checked against the 5.8.4 source.** The shared
file-system node is ``Shared=(Type=FileSystem, ..., EnvPathOverride=UE-SharedDataCachePath,
EditorOverrideSetting=SharedDerivedDataCache, CommandLineOverride=SharedDataCachePath)``
(``BaseEngine.ini:2868``). ``FFileSystemCacheStoreParams::Parse``
(``FileSystemCacheStore.cpp:3005-3057``) applies, in order: ``Path=``, the
environment variable, the **HKCU** value ``Epic Games\\GlobalDataCachePath\\
UE-SharedDataCachePath`` (``:3029``; the artist's Editor Preferences write
it and FR-UE-27 does not isolate HKCU), the command line (``:3036-3041``)
and the editor setting (``:3043-3057``). So ``-SharedDataCachePath=None``
outranks HKCU, and ``None`` disables the store (``:1037``). The editor
setting outranks the command line, which is why ``zen_guard`` refuses a
non-empty ``SharedDerivedDataCache`` / ``LocalDerivedDataCache`` ``Path`` in
project and farm-profile config. The Zen and Cloud shared hosts
(``BaseEngine.ini:2741, 2849``) default to ``Host=None`` and read no
registry value; their env overrides (``UE-ZenSharedDataCacheHost``,
``UE-CloudDataCacheHost``) are removed by the FR-UE-18 ``^UE[-_]`` scrub, so
no ``=None`` host switch is needed (``-ZenSharedDataCacheHost=``/
``-CloudDataCacheHost=`` do exist as command-line host overrides).

**Loopback setting, checked against
the UE 5.8.4 source on the dev machine:** the spec's ``AllowRemoteNetworkService=false``
does not exist in 5.8. ``[Zen.AutoLaunch]`` is read by
``ZenServerInterface.cpp:1562-1566`` as ``RemoteNetworkService`` (a string:
``None``, ``Unsecured`` or ``GeneratedStaticKey``, parsed at ``:1299-1318``),
and ``DetermineCmdLineWithoutTransientComponents`` (``:2085-2090``) adds
``--http-forceloopback`` to zenserver's command line only for ``None``.
``BaseEngine.ini:2725`` sets ``RemoteNetworkService=GeneratedStaticKey``,
so without the override the farm zenserver would accept remote clients.
The comma form is supported: ``FConfigFile::OverrideFromCommandline``
(``ConfigCacheIni.cpp:2317-2408``) splits a ``-ini:<Name>:`` token on
``,`` (``PropertySeperator``, ``:1721``) and applies every pair; it also
applies **every** ``-ini:Engine:`` token, not only the first. The
per-phase listener check (``zen_port.check_loopback``) stays in any case.

**Slots (FR-PC-SLOT-2).** Slot 0's Zen keeps its data in ``CACHE_DIR\\zen\\data``;
slot ``n >= 1`` uses ``CACHE_DIR\\zen-s<n>\\data`` (the ``slot`` argument below;
``slot.Slot`` pairs it with the slot's port).

**One file cache for every slot (#809).** ``CACHE_DIR\\zen\\fs`` belongs to all
slots, so a slot finds the shaders another one finished. UE writes a new entry
to its Zen and to the file cache, asks the file cache when its Zen has none, and
then stores the answer in its Zen (``DerivedDataCacheStoreHierarchy.cpp``,
``TPutBatch``, ``TGetBatch::CompleteRequest``). Several UE processes may use the folder
at once: it is the kind of store UE uses for a team's network folder.

* A file is written under a name of its own (``Temp.<guid>``) and gets its real
  name when it is complete (``FileSystemCacheStore.cpp`` ``SaveFile``), so a
  reader finds the whole file or none. A hash at the end refuses a damaged one
  (``LoadFileWithHash``). An entry that is missing is made again.
* UE removes what nobody used for 34 days, from every process that runs; a file
  or folder that goes away meanwhile is again only a missing entry.
* Nothing in the worker empties this folder. A Zen folder of one slot can go
  without touching it.

``is_farm_zenserver(proc, cache_dir)`` (FR-UE-23, Sec R3-W1, FR-PC-SLOT-3)
is True only when the image is the system's zenserver (``image_names``), the owner equals
the worker's and the parsed ``--data-dir`` **equals** one slot's data folder
(``CACHE_DIR\\zen\\data`` or ``CACHE_DIR\\zen-s<n>\\data``, ``n`` 1-15; both
forms, quotes stripped, ``GetLongPathNameW``, ``normcase``). Anything
unreadable is not a farm zenserver.
"""
import logging
import os
import re
import sys
from pathlib import Path
from typing import Iterable, Optional, Sequence, Tuple

import psutil

from sethlans_worker_agent.config_unreal import ZEN_PORT_SLOTS as ZEN_SLOTS
from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import image_names, system_table, win32_proc, winpath
from shared import owner_only_acl

logger = logging.getLogger(__name__)

ZEN_DIR = 'zen'
ZEN_DATA = 'data'
ZEN_FS = 'fs'
UE_DEFAULT_ZEN_PORT = 8558
ZEN_LOOPBACK_SETTING = '[Zen.AutoLaunch]:RemoteNetworkService=None'
# Disables the file-system shared DDC (FileSystemCacheStore.cpp:1037 "None").
SHARED_DDC_DISABLED = '-SharedDataCachePath=None'
DATA_DIR_OPTION = '--data-dir'
# What would end an entry of the -ini: token early or break the command line (ConfigCacheIni.cpp:2317-2408).
_NOT_IN_INI_ENTRY = re.compile(r'[\s,"\x00-\x1f\x7f]')
_NOT_IN_INI_NAME = re.compile(r'[\s,"\x00-\x1f\x7f\[\]=:]')


def check_slot(slot) -> int:
    if isinstance(slot, bool) or not isinstance(slot, int) or not 0 <= slot < ZEN_SLOTS:
        raise ValueError(f"an Unreal slot must be an integer in 0..{ZEN_SLOTS - 1} (got {slot!r})")
    return slot


def zen_dir(cache_dir, slot: int = 0) -> str:
    """``CACHE_DIR\\zen`` for slot 0, ``CACHE_DIR\\zen-s<n>`` for slot ``n``."""
    slot = check_slot(slot)
    return winpath.join(cache_dir, ZEN_DIR if slot == 0 else f"{ZEN_DIR}-s{slot}")


def zen_data_dir(cache_dir, slot: int = 0) -> str:
    return winpath.join(zen_dir(cache_dir, slot), ZEN_DATA)


def zen_fs_dir(cache_dir) -> str:
    """The file cache every slot shares (#809)."""
    return winpath.join(zen_dir(cache_dir), ZEN_FS)


def own_fs_dirs(cache_dir) -> Tuple[str, ...]:
    """Where slots 1 and up kept a file cache of their own before they shared one (#809)."""
    return tuple(winpath.join(zen_dir(cache_dir, n), ZEN_FS) for n in range(1, ZEN_SLOTS))


def _ini_entry(section: str, key: str, value: str) -> str:
    if (not section or not key or _NOT_IN_INI_NAME.search(section) or _NOT_IN_INI_NAME.search(key)
            or _NOT_IN_INI_ENTRY.search(value)):
        raise ValueError(f"the engine setting [{section}] {key}={value} cannot be given on the command line")
    return f",[{section}]:{key}={value}"


def zen_ini_token(port: int, entries: Iterable[system_table.IniEntry] = ()) -> str:
    """The single ``-ini:Engine:`` token every launch carries (FR-UE-6), with further ``(section, key, value)`` entries.

    A key may start with ``+`` (add to an array). Raises ``ValueError`` for an entry the token cannot carry.
    """
    return (f"-ini:Engine:[Zen.AutoLaunch]:DesiredPort={int(port)},{ZEN_LOOPBACK_SETTING}"
            + ''.join(_ini_entry(*entry) for entry in entries))


def zen_flags(cache_dir, port: int, slot: int = 0,
              entries: Iterable[system_table.IniEntry] = ()) -> Tuple[str, str, str, str]:
    """``ZEN_FLAGS`` for slot ``slot`` of ``cache_dir`` on ``port`` (FR-UE-6, FR-UE-26); ``entries``: ``zen_ini_token``."""
    if int(port) == UE_DEFAULT_ZEN_PORT:
        raise ValueError(f"the farm Zen port must not be {UE_DEFAULT_ZEN_PORT}")
    return (f"-ZenDataPath={zen_data_dir(cache_dir, slot)}",
            f"-LocalDataCachePath={zen_fs_dir(cache_dir)}",
            SHARED_DDC_DISABLED,
            zen_ini_token(port, entries))


def ensure_zen_dirs(cache_dir, slot: int = 0) -> None:
    """Create the slot's ``zen[-s<n>]/`` and ``data`` and the shared ``zen/fs`` owner-only, or check them (no links)."""
    for path in (zen_dir(cache_dir, slot), zen_data_dir(cache_dir, slot), zen_dir(cache_dir), zen_fs_dir(cache_dir)):
        fs_safe.ensure_owned_dir(Path(path))


def _strip_quotes(text: str) -> str:
    text = text.strip()
    while len(text) >= 2 and text[0] == text[-1] and text[0] in '"\'':
        text = text[1:-1].strip()
    return text


def normalize_path(path: str) -> str:
    """Quotes stripped, ``GetLongPathNameW``-expanded, ``normcase``-d, no trailing separator."""
    text = _strip_quotes(str(path))
    if not text:
        return ''
    text = winpath.normpath(text)
    text = win32_proc.long_path_name(text)
    text = winpath.normcase(winpath.normpath(text))
    stripped = text.rstrip('\\/')
    return stripped if stripped and not stripped.endswith(':') else text


def parse_data_dir(cmdline: Sequence[str]) -> Optional[str]:
    """The ``--data-dir`` value (``--data-dir <p>`` or ``--data-dir=<p>``), quotes stripped."""
    args = list(cmdline)
    for index, arg in enumerate(args):
        if arg == DATA_DIR_OPTION:
            return _strip_quotes(args[index + 1]) if index + 1 < len(args) else None
        if arg.startswith(DATA_DIR_OPTION + '='):
            return _strip_quotes(arg[len(DATA_DIR_OPTION) + 1:])
    return None


def owned_by_worker(proc, worker_sid: Optional[str] = None) -> bool:
    """True when ``proc``'s owner is the worker's account; raises ``OSError``/``psutil.Error`` if unreadable."""
    if sys.platform == 'win32':
        sid = worker_sid or owner_only_acl.current_user_sid()
        return win32_proc.process_owner_sid(proc.pid) == sid
    return proc.uids().real == os.geteuid()


def may_be_ours(proc) -> bool:
    """False for another account's process on Linux and macOS, where the owner is asked before anything else.

    psutil reads the command line when it may not read the image: that can wait forever for a process stuck in
    a driver, and it says whatever its owner wrote there. On Windows the callers' own checks decide.
    """
    if sys.platform == 'win32':
        return True
    try:
        return owned_by_worker(proc)
    except (psutil.Error, OSError):
        return False


def farm_data_dirs(cache_dir) -> frozenset:
    """Every slot's Zen data folder, normalized (FR-PC-SLOT-3)."""
    return frozenset(normalize_path(zen_data_dir(cache_dir, n)) for n in range(ZEN_SLOTS))


def is_farm_zenserver(proc, cache_dir, worker_sid: Optional[str] = None, slot: Optional[int] = None) -> bool:
    """True only for this worker's own farm zenserver (FR-UE-23, FR-UE-26, FR-PC-SLOT-3).

    ``slot=None`` (the orphan sweep) accepts any slot's data folder; ``slot=n`` (the port checks) only slot n's.
    """
    try:
        if not may_be_ours(proc) or not image_names.is_zen(image_names.program_name(proc)):
            return False
        data_dir = parse_data_dir(proc.cmdline())
        wanted = farm_data_dirs(cache_dir) if slot is None else {normalize_path(zen_data_dir(cache_dir, slot))}
        if not data_dir or normalize_path(data_dir) not in wanted:
            return False
        return owned_by_worker(proc, worker_sid)
    except (psutil.Error, OSError, ValueError, IndexError):
        return False


def zenserver_images(engine_roots: Iterable, profile_dir=None) -> frozenset:
    """``normcase``-d exact image paths a farm zenserver runs from (hang-CPU exclusion)."""
    record = system_table.current()
    images = {winpath.normcase(winpath.join(root, *record.engine_zen)) for root in engine_roots}
    if profile_dir is not None:
        images.add(winpath.normcase(winpath.join(profile_dir, *record.profile_zen)))
    return frozenset(images)
