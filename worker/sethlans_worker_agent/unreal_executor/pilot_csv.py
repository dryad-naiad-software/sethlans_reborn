# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The pilot's CSV profiler capture (Unreal foundation FR-UE-25 "CSV
location", FR-UE-27 "Pilot CSV captures"; Dom R3-10).

The capture lives in the farm profile's
``P\\Profile\\AppData\\Local\\UnrealEngine\\5.8\\Saved\\Profiling\\CSV\\``.

**A short render leaves the file empty or cut (#826).** A pilot's capture
(``-csvCaptureFrames=5000000``) never ends: Unreal quits first. While it
renders, a row is written only once 128 later frames exist
(``csv.FramesToBuffer``, ``CsvProfiler.cpp:209``), and it then waits in a
128 KB buffer (``csv.WriteBufferSize``, ``:201``). At exit Unreal stops the
writing thread and drops what is left (``~FCsvProfiler``, ``:3835``). So a
render of fewer than about 130 frames gives a file of 0 bytes, a longer one
a file without its last 128 frames or more. No figure is then ``None``, never
0, and the pilot's peak is the card's own.

The farm does not end the capture itself. ``csvprofile stop`` needs the frame
after the one it is asked in (``TryEndCaptureInternal``, ``:4223``). The last
moment the farm can ask is the end of the last queue job, and Movie Render
Queue asks Unreal to quit in that same frame
(``MovieRenderPipelineCommandLine.cpp:82``). Asked earlier it would leave out
frames. The two settings above are read when the capture starts (``:3950``,
``:3986``), before the engine reads a console variable the farm could send.

**Location.** 5.8.4 logs the file
name only when a capture ends normally: ``CsvProfiler.cpp:4533``
``"Capture Ended. Writing CSV to file : %ls"``, so that line is absent from a
pilot's render log. The file is therefore found by, in order:

1. the ``Writing CSV to file`` line when present (its path must lie in the
   farm CSV directory);
2. otherwise the files **new** in that directory since the render launched
   (a before/after listing of a directory only farm launches write, in a
   farm profile the pilot's slot holds exclusively, render per card
   FR-PC-SLOT-2); exactly one new ``.csv`` file is accepted, more than one
   gives no CSV. ``P`` is the job's slot's profile (``FlowConfig.profile``).

The chosen file must be a regular file (no reparse point), at most 256 MB,
inside that directory; it is moved into ``j/<...>/logs/``. Any failure
gives ``csv_local_used_peak_mb = None`` (the pilot still succeeds on the
card term). ``GPUMem/LocalUsedMB`` exists on Windows only (``RHIStats.cpp:92``,
inside ``PLATFORM_MICROSOFT``), so on Linux it is always ``None``. ``TextureStreaming/StreamingPool`` (the
texture streaming budget in MB, 0 on every row when streaming is off:
``StreamingManagerTexture.cpp``) is for the summary only; whether streaming was
on comes from the render log (``texture_streaming.seen``). Both are parsed one
physical line at a time; an
over-limit row (UE 5.8's huge first ``EVENTS`` row, #232) or a truncated
last row is skipped; only finite values in ``[0, MAX_PEAK_MB]`` count. The folder
chain from ``P`` down is ``lstat``-checked (no link, all directories) before
it is listed or read.
"""
import csv
import logging
import math
import os
import re
import stat
from pathlib import Path
from typing import FrozenSet, List, NamedTuple, Optional

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import system_table, winpath
from sethlans_worker_agent.unreal_executor.log_tail import iter_log_lines
from shared.unreal.vram_gate import MAX_PEAK_MB

logger = logging.getLogger(__name__)

MAX_CSV_BYTES = 256 * 1024 * 1024
MAX_LINE_CHARS = 16 * 1024 * 1024  # a longer line is skipped without parsing
COLUMN = 'GPUMem/LocalUsedMB'  # Windows only
POOL_COLUMN = 'TextureStreaming/StreamingPool'
WRITING_LINE = re.compile(r'LogCsvProfiler: (?:\w+: )?Capture Ended\. Writing CSV to file : (.{1,1024})$')


class CsvPeaks(NamedTuple):
    """The largest value of each column; ``None`` for a column the capture does not have, or no capture."""
    local_used_mb: Optional[int] = None
    streaming_pool_mb: Optional[float] = None


def csv_dir(profile) -> Path:
    return Path(profile).joinpath(*system_table.current().csv_folder)


def safe_csv_dir(profile) -> Optional[Path]:
    """The CSV folder, or None unless ``P`` and every folder down to it is a real directory.

    A junction anywhere on the chain (planted by project code running as the
    worker user) could otherwise make the worker read, or move, a file from
    another place; with it, there is simply no CSV value.
    """
    path = Path(profile)
    for part in ('',) + system_table.current().csv_folder:
        path = path / part if part else path
        try:
            st = fs_safe.lstat(path)
        except OSError:
            return None
        if fs_safe.is_reparse(st) or not stat.S_ISDIR(st.st_mode):
            return None
    return path


def listing(profile) -> FrozenSet[str]:
    """Names in the farm CSV folder (empty when it is missing or unsafe)."""
    directory = safe_csv_dir(profile)
    if directory is None:
        return frozenset()
    try:
        return frozenset(entry.name for entry in os.scandir(fs_safe.long_path(directory)))
    except OSError:
        return frozenset()


def logged_path(log_path) -> Optional[str]:
    found = None
    try:
        for line in iter_log_lines(log_path):
            match = WRITING_LINE.search(line.rstrip('\r\n'))
            if match:
                found = match.group(1).strip()
    except OSError:
        return None
    return found


def _inside(path: str, directory: Path) -> bool:
    root = winpath.normcase(str(directory)).rstrip('\\/')
    candidate = winpath.normcase(winpath.normpath(path.replace('/', '\\') if winpath.is_windows_style(path)
                                                  else path))
    return candidate.startswith(root + ('\\' if winpath.is_windows_style(root) else '/'))


def locate(log_path, profile, before: FrozenSet[str]) -> Optional[Path]:
    directory = safe_csv_dir(profile)
    if directory is None:
        return None
    named = logged_path(log_path)
    if named:
        if not _inside(named, directory):
            logger.warning("The pilot CSV %s is outside the farm profile; ignored.", named[:300])
            return None
        return directory / Path(named.replace('\\', '/')).name
    new = sorted(name for name in listing(profile) - before if name.lower().endswith('.csv'))
    if len(new) != 1:
        if new:
            logger.warning("%d new CSV captures in %s; none is used.", len(new), directory)
        return None
    return directory / new[0]


def _regular(path: Path) -> bool:
    try:
        st = fs_safe.lstat(path)
    except OSError:
        return False
    return stat.S_ISREG(st.st_mode) and not fs_safe.is_reparse(st) and st.st_size <= MAX_CSV_BYTES


def _value(row, column) -> Optional[float]:
    try:
        value = float(row[column])
    except (ValueError, IndexError, OverflowError):
        return None
    return value if math.isfinite(value) and 0 <= value <= MAX_PEAK_MB else None


def _row(line: str) -> Optional[list]:
    """One physical line parsed as a CSV row, or None when it is over a limit or malformed."""
    if len(line) > MAX_LINE_CHARS:
        return None
    try:
        return next(csv.reader([line]), None)
    except csv.Error:
        return None


def _larger(peak: Optional[float], value: Optional[float]) -> Optional[float]:
    return value if peak is None or (value is not None and value > peak) else peak


def peaks(path) -> CsvPeaks:
    """The largest finite ``GPUMem/LocalUsedMB`` and ``TextureStreaming/StreamingPool`` in ``[0, MAX_PEAK_MB]``.

    Rows are parsed one physical line at a time, so an over-limit row is
    **skipped**, never the end of the scan (#232): UE 5.8 puts a ~447 KB
    ``EVENTS`` field (the engine-init events) in the *first* data row, above
    the default 128 KiB ``csv.field_size_limit``, which is left alone (review
    L6). Lines above ``MAX_LINE_CHARS`` are skipped unparsed; the file itself
    is bounded by ``MAX_CSV_BYTES`` before this runs. UE's rows hold no
    embedded newlines (the events are ``;``-separated).
    """
    skipped = 0
    with open(fs_safe.long_path(path), newline='', encoding='utf-8', errors='replace') as handle:
        header = _row(handle.readline(MAX_LINE_CHARS + 1).rstrip('\r\n'))
        columns = [header.index(name) if name in header else None for name in (COLUMN, POOL_COLUMN)] if header else []
        found: List[Optional[float]] = [None, None]
        for line in handle if any(column is not None for column in columns) else ():
            row = _row(line.rstrip('\r\n'))
            if row is None:
                skipped += 1
                continue
            if len(row) >= len(header) - 2:
                found = [peak if column is None else _larger(peak, _value(row, column))
                         for peak, column in zip(found, columns)]
    if skipped:
        logger.info("Pilot CSV: skipped %d over-limit or malformed row(s).", skipped)
    used, pool = found
    return CsvPeaks(None if used is None else int(round(used)), pool)


def collect(log_path, profile, before: FrozenSet[str], logs_dir) -> CsvPeaks:
    """Locate, check, move and parse the capture; no figure on any failure. Never raises."""
    try:
        path = locate(log_path, profile, before)
        if path is None or not _regular(path):
            return CsvPeaks()
        moved = Path(logs_dir) / f"pilot.{path.name}"
        os.replace(fs_safe.long_path(path), fs_safe.long_path(moved))
        return peaks(moved)
    except (OSError, csv.Error, ValueError, OverflowError) as exc:
        logger.warning("The pilot CSV capture could not be collected: %s", exc)
        return CsvPeaks()
