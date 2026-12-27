# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Orphan sweep (Unreal foundation FR-UE-23; Conc H1, Sec R3-W1; review S2, S6, L5).

``sweep(cache_dir, engine_roots)`` runs as FR-PA-18 step 1, before any
deletion. It kills:

1. every process listed in a ``j/*/procs.json`` ledger that is alive, whose
   start and ``exe`` match the entry (guards PID reuse; the start is the
   create time, on Linux the kernel's start mark, which no clock
   correction moves, UL-PROC-2), whose owner is
   the worker's account and whose image lies under a detected engine root or
   ``CACHE_DIR`` (an entry without an image is skipped); a listed zenserver
   only if it is this worker's farm zenserver;
2. every ``UnrealEditor-Cmd.exe``, ``UnrealEditor.exe``,
   ``ShaderCompileWorker.exe`` or ``CrashReportClient*.exe`` (without the
   ending on Linux; ``image_names``) whose image lies
   under a detected engine root (exact, case-insensitive path prefix) **and**
   whose command line names ``CACHE_DIR`` **as a path**: the normalized
   cache path preceded by the start, whitespace, a quote or ``=`` and
   followed by a separator, a quote, whitespace or the end. ``D:\\ue`` does
   not match ``D:\\UE_Projects\\...``, nor ``D:\\uecache`` ``D:\\uecache2``.
   The working directory is no signal (UE resets it to
   ``Engine\\Binaries\\Win64``) and is not used;
3. a farm zenserver (``zen_private.is_farm_zenserver``: image, owner SID and
   an **equal** ``--data-dir``), also when no ledger lists it.

Any other zenserver is never swept, and the name rule is not widened to
``crashpad_handler``/``UnrealTraceServer`` (other applications use those
images; the ledger covers the job's own). ``AccessDenied`` and
``NoSuchProcess`` are tolerated (a target that is gone, or whose PID now
belongs to another process, is no survivor). Processes are enumerated afresh
each time (``utils.process_scan.fresh_processes``, issue #405). UE editor roots are killed first (so they
cannot relaunch workers), then the rest; the processes are re-enumerated
once afterwards. ``SweepResult.survivors`` lists what did not die.

**Contract for the executor:** recovery calls its ``sweep`` hook with no
arguments and ignores the return value, so pass a closure::

    def _sweep():
        result = orphans.sweep(cache_dir, engine_roots, worker_sid)
        if result.survivors:
            runtime.disable_until_restart("orphaned Unreal processes")

    recovery.recover(prepared, limits, keep_job_logs=..., sweep=_sweep)

Called only that way (FR-PA-18 step 1). If the closure raises, recovery
stops with its sweep disable reason and deletes nothing.
"""
import json
import logging
import os
import re
import stat
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Pattern, Tuple

import psutil

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import image_names, winpath, zen_private
from sethlans_worker_agent.unreal_executor.process_wait import wait_gone
from sethlans_worker_agent.utils.process_scan import fresh_processes
from shared import process_mark

logger = logging.getLogger(__name__)

LEDGER_NAME = 'procs.json'
MAX_LEDGER_BYTES = 4 * 1024 * 1024
ZEN_IMAGES = (zen_private.ZEN_IMAGE_WINDOWS, zen_private.ZEN_IMAGE_POSIX)
CREATE_TIME_TOLERANCE = 0.01
KILL_WAIT_SECONDS = 10.0
# How a ledger entry names the start of its process; None: by its create time.
START_MARK: Optional[Callable] = process_mark.start_mark if sys.platform == 'linux' else None
Survivors = Tuple[Tuple[int, str], ...]


@dataclass(frozen=True)
class SweepResult:
    killed: Survivors = ()
    errors: int = 0
    survivors: Survivors = ()


def _read_ledger(ledger: Path) -> List[dict]:
    st = fs_safe.lstat(ledger)
    if fs_safe.is_reparse(st) or not stat.S_ISREG(st.st_mode):
        return []
    with open(fs_safe.long_path(ledger), 'rb') as handle:
        data = handle.read(MAX_LEDGER_BYTES + 1)
    if len(data) > MAX_LEDGER_BYTES:
        return []
    items = json.loads(data.decode('utf-8')).get('procs', [])
    return [item for item in items if isinstance(item, dict)]


def read_ledgers(cache_dir) -> List[dict]:
    """Entries of every ``j/*/procs.json`` (links are not followed; bad files are skipped)."""
    entries: List[dict] = []
    jobs = Path(cache_dir) / 'j'
    try:
        if fs_safe.is_reparse(fs_safe.lstat(jobs)):
            return entries
        names = sorted(os.listdir(fs_safe.long_path(jobs)))
    except OSError:
        return entries
    for name in names:
        try:
            if not fs_safe.is_reparse(fs_safe.lstat(jobs / name)):
                entries.extend(_read_ledger(jobs / name / LEDGER_NAME))
        except (OSError, ValueError, AttributeError, TypeError, RecursionError):  # project code can write the file
            continue
    return entries


def _under(path: str, roots: Iterable[str]) -> bool:
    """``path`` lies below one of ``roots`` (already ``winpath.normcase``-d)."""
    folded = winpath.normcase(path)
    return any(folded.startswith((root.rstrip('\\/') + '\\', root.rstrip('\\/') + '/')) for root in roots)


def cache_reference_pattern(cache_dir) -> Pattern:
    """``CACHE_DIR`` as a whole path inside a command line folded by ``fold_for(cache_dir)`` (Sec S2)."""
    fold = fold_for(cache_dir)
    spellings = {fold(str(cache_dir).rstrip('\\/')), zen_private.normalize_path(str(cache_dir))}
    alternatives = '|'.join(re.escape(text) for text in sorted(spellings) if text)
    return re.compile(r'(?:^|[\s"\'=])(?:' + alternatives + r')(?=[\\/"\'\s]|$)')


def fold_for(cache_dir) -> Callable[[str], str]:
    """The case fold of ``CACHE_DIR``'s path flavour (``ntpath`` for a drive path on every platform)."""
    return winpath.module_for(str(cache_dir)).normcase


def _references(proc, pattern: Pattern, fold: Callable[[str], str]) -> bool:
    try:
        return pattern.search(fold(' '.join(proc.cmdline()))) is not None
    except (psutil.Error, OSError):
        return False


def _is_ue_image(name: str, names: image_names.ImageNames) -> bool:
    return (image_names.is_editor(name, names) or image_names.is_shader_worker(name, names)
            or image_names.is_crash_reporter(name, names))


def _same_start(entry: dict, proc, start_mark: Optional[Callable]) -> bool:
    if start_mark is None:
        return abs(proc.create_time() - float(entry['create_time'])) <= CREATE_TIME_TOLERANCE
    boot_id = entry['boot_id']
    return bool(boot_id) and process_mark.StartMark(int(entry['started']), boot_id) == start_mark(proc.pid)


def _ledger_match(entry: dict, process_factory: Callable, trusted_roots: List[str], worker_sid: Optional[str],
                  start_mark: Optional[Callable]):
    try:
        exe = str(entry.get('exe') or '')
        if not exe or not _under(exe, trusted_roots):
            return None
        proc = process_factory(int(entry['pid']))  # before the mark: ``kill`` refuses any later process on the PID
        if not zen_private.may_be_ours(proc) or not _same_start(entry, proc, start_mark):
            return None
        if winpath.normcase(proc.exe() or '') != winpath.normcase(exe):
            return None
        return proc if zen_private.owned_by_worker(proc, worker_sid) else None
    except (psutil.Error, OSError, KeyError, TypeError, ValueError, OverflowError, process_mark.ProcessGone):
        return None


class _Sweep:

    def __init__(self, cache_dir, engine_roots, worker_sid: Optional[str]):
        self.cache_dir = cache_dir
        self.pattern = cache_reference_pattern(cache_dir)
        self.fold = fold_for(cache_dir)
        self.roots = [winpath.normcase(str(root)) for root in engine_roots]
        self.trusted = self.roots + [winpath.normcase(str(cache_dir))]
        self.worker_sid = worker_sid
        self.targets: Dict[int, object] = {}
        self.errors = 0
        self.names = image_names.current()

    def consider_ledger(self, proc) -> None:
        name = image_names.program_name(proc)
        if not name:
            return
        if name in ZEN_IMAGES and not zen_private.is_farm_zenserver(proc, self.cache_dir, self.worker_sid):
            return
        self.targets[proc.pid] = proc

    def consider_running(self, proc) -> None:
        if self.targets.get(proc.pid) == proc:
            return  # by its ledger: the command line of a process stuck in a driver may never be answered
        if not zen_private.may_be_ours(proc):
            return
        name = image_names.program_name(proc)
        if name in ZEN_IMAGES:
            if zen_private.is_farm_zenserver(proc, self.cache_dir, self.worker_sid):
                self.targets[proc.pid] = proc
            return
        if not _is_ue_image(name, self.names):
            return
        try:
            exe = proc.exe() or ''
        except (psutil.Error, OSError):
            return
        if _under(exe, self.roots) and _references(proc, self.pattern, self.fold):
            self.targets[proc.pid] = proc

    def _kill_order(self, proc) -> Tuple[int, int]:
        return (0 if image_names.is_editor(image_names.program_name(proc), self.names) else 1, proc.pid)

    def kill(self, targets: Dict[int, object]) -> Tuple[List[Tuple[int, str]], List]:
        procs = sorted(targets.values(), key=self._kill_order)
        killed, waiting = [], []
        for proc in procs:
            try:
                exe = proc.exe() or proc.name()
                proc.kill()
                killed.append((proc.pid, exe))
            except psutil.NoSuchProcess:
                continue  # gone or PID reused: waiting on the PID would wait on another process
            except (psutil.Error, OSError):
                self.errors += 1
            waiting.append(proc)
        return killed, wait_gone(waiting, KILL_WAIT_SECONDS)  # a zombie nobody reaps is gone (issue #627)


def _running(process_iter: Callable, state: _Sweep) -> List:
    try:
        return [proc for proc in process_iter() if proc.pid != os.getpid()]
    except (psutil.Error, OSError):
        state.errors += 1
        return []


def _describe(procs: Iterable) -> Survivors:
    out = []
    for proc in procs:
        try:
            out.append((proc.pid, proc.exe() or proc.name()))
        except (psutil.Error, OSError):
            out.append((proc.pid, '?'))
    return tuple(sorted(out))


def sweep(cache_dir, engine_roots: Iterable, worker_sid: Optional[str] = None,
          process_iter: Callable = fresh_processes, process_factory: Callable = psutil.Process,
          start_mark: Optional[Callable] = START_MARK) -> SweepResult:
    """FR-UE-23: kill orphaned farm UE processes. Never raises."""
    state = _Sweep(cache_dir, list(engine_roots), worker_sid)
    for entry in read_ledgers(cache_dir):
        proc = _ledger_match(entry, process_factory, state.trusted, worker_sid, start_mark)
        if proc is not None and proc.pid != os.getpid():
            state.consider_ledger(proc)
    for proc in _running(process_iter, state):
        state.consider_running(proc)
    first, state.targets = state.targets, {}
    killed, alive = state.kill(first)
    for proc in _running(process_iter, state):  # one re-enumeration: anything relaunched meanwhile
        if proc.pid not in first or proc != first[proc.pid]:  # != : another process on a freed PID (#405)
            state.consider_running(proc)
    if state.targets:
        late_killed, late_alive = state.kill(state.targets)
        killed, alive = killed + late_killed, alive + late_alive
    result = SweepResult(killed=tuple(killed), errors=state.errors, survivors=_describe(alive))
    if result.killed:
        logger.warning("Orphan sweep killed %d Unreal process(es): %s", len(result.killed), result.killed)
    if result.survivors:
        logger.error("Orphan sweep could not kill: %s", result.survivors)
    return result
