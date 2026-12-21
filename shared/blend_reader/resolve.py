# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Sorting external paths into found and missing (Blender scenes SC-RD-7).

``resolve_external(paths, entries, blend_path)`` is pure:

* ``//x`` resolves against the ``.blend``'s folder inside the zip, with
  ``\\`` read as ``/`` (Blender writes ``//lib\\props.blend`` on Windows);
  ``..`` may climb to the zip root; past it the path is missing ("outside
  the zip");
* the result must name a zip entry **exactly**; a match only in letter
  case is missing ("differs only in letter case; Linux workers will not
  find it");
* a sequence matches the last digit run of its file name before the
  extension as ``[0-9]+`` (as ``BLI_path_sequence_decode`` reads it); tiles
  match ``<UDIM>`` as four digits and ``<UVTILE>`` as ``u[0-9]+_v[0-9]+``; a
  tiled image saved without a token (Blender 2.82 to 2.93) has its last
  four-digit run read as ``<UDIM>``. Digits are ASCII only, as Blender's
  ``isdigit`` (Python's ``\\d`` also matches other scripts' digits);
* a volume or cache sequence (``FRAME``) matches as a sequence only when
  that digit run ends right at the extension (``BLI_path_frame_get``),
  else exactly (#427);
* a sequencer image strip of one numbered sequence (``ELEMENTS``) is one
  external file: each element read is looked up exactly, and the first
  missing one is its one ``missing_files`` entry (SC-RD-11);
* an absolute path (``/x``, ``C:\\x``, ``\\\\host\\x``) is missing
  ("absolute path"); so is a relative path without ``//``, which Blender
  reads against its working folder ("not relative to the .blend");
* for a ``.blend`` asset (``entries`` is ``None``) every path is missing.

The zip's entries are indexed once: exact names, sequences by (folder,
text before the digits, text after) and tiles by (folder, shape), so a
lookup is a dict hit. Tile names in one shape are compared one by one, at
most ``pattern_checks`` comparisons in all; a tile path past that, like a
path the kept budget dropped, is counted as ``unchecked``. The deadline is
checked on every path and every 4,096 entries.

The result holds ``external_files`` (the count), ``missing_files`` (at most
200 ``{"path", "kind", "reason"}``), ``missing_more`` (the rest) and
``unchecked`` (not part of the reply; it feeds a warning).
"""
import re
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Tuple

from shared.archive_rules.zip_rules import fold_key
from shared.blend_reader.external import ELEMENTS, EXACT, FRAME, SEQUENCE, TILES, ExternalPath
from shared.blend_reader.limits import NO_DEADLINE, Deadline, ReaderLimits

MAX_MISSING = 200
OUTSIDE = "outside the zip"
CASE_ONLY = "differs only in letter case; Linux workers will not find it"
ABSOLUTE = "absolute path"
NOT_RELATIVE = "not relative to the .blend"
NOT_IN_ZIP = "not in the zip"
NOT_UPLOADED = "not in the upload"
UNCHECKED = object()
_DRIVE = re.compile(r'^[A-Za-z]:')
_DIGITS = re.compile(r'[0-9]+')  # ASCII, as Blender's isdigit; never \d
_TOKENS = {'<UDIM>': r'[0-9]{4}', '<UVTILE>': r'u[0-9]+_v[0-9]+'}
_TOKEN_SPLIT = re.compile('(<UDIM>|<UVTILE>)')
_TILE_SHAPE = re.compile(r'u[0-9]+_v[0-9]+|(?<![0-9])[0-9]{4}(?![0-9])')


def join(blend_path: str, relative: str) -> Optional[str]:
    """``relative`` against the ``.blend``'s folder; ``None`` past the zip root."""
    parts = blend_path.replace('\\', '/').split('/')[:-1]
    for part in relative.replace('\\', '/').split('/'):
        if part in ('', '.'):
            continue
        if part == '..':
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(part)
    return '/'.join(parts)


def _extension_start(name: str) -> int:
    end = name.rfind('.')
    return end if end > 0 else len(name)


def _last_digits(name: str) -> Optional[re.Match]:
    """The last digit run before the extension (``BLI_path_sequence_decode``)."""
    found = None
    for found in _DIGITS.finditer(name, 0, _extension_start(name)):
        pass
    return found


def _frame_digits(name: str) -> bool:
    """Digits end right at the extension (``BLI_path_frame_get``)."""
    digits = _last_digits(name)
    return digits is not None and digits.end() == _extension_start(name)


def sequence_key(relpath: str) -> Optional[Tuple[str, str, str]]:
    """(folder, text before the last digit run, text after it), or ``None`` without digits."""
    folder, _, name = relpath.rpartition('/')
    digits = _last_digits(name)
    return None if digits is None else (folder, name[:digits.start()], name[digits.end():])


def _shape(name: str) -> str:
    return _TILE_SHAPE.sub(lambda m: '<UVTILE>' if m.group().startswith('u') else '<UDIM>', name)


def _tile_name(name: str) -> Optional[str]:
    """The file name with a tile token; the last four-digit run becomes ``<UDIM>`` when there is none."""
    if _TOKEN_SPLIT.search(name):
        return name
    runs = [m for m in _DIGITS.finditer(name, 0, _extension_start(name)) if len(m.group()) == 4]
    return None if not runs else name[:runs[-1].start()] + '<UDIM>' + name[runs[-1].end():]


def _fold(key: Tuple[str, ...]) -> Tuple[Tuple[str, ...], ...]:
    return tuple(fold_key(part) for part in key)


class _Index:
    def __init__(self, entries: Iterable[str], limits: ReaderLimits, deadline: Deadline):
        self.exact, self.folded = set(), set()
        self.sequences, self.sequences_folded = set(), set()
        self.tiles: Dict[tuple, List[str]] = defaultdict(list)
        self.checks_left = limits.pattern_checks
        for number, entry in enumerate(entries):
            if number % 4096 == 0:
                deadline.check()
            self.exact.add(entry)
            self.folded.add(fold_key(entry))
            key = sequence_key(entry)
            if key is not None:
                self.sequences.add(key)
                self.sequences_folded.add(_fold(key))
            folder, _, name = entry.rpartition('/')
            if _TILE_SHAPE.search(name):
                self.tiles[_fold((folder, _shape(name)))].append(entry)

    def _tiles(self, folder: str, name: str):
        """``None`` when found, the missing reason, or ``UNCHECKED`` past the comparison budget."""
        pieces = _TOKEN_SPLIT.split(name)
        shape = ''.join(piece if piece in _TOKENS else _shape(piece) for piece in pieces)
        candidates = self.tiles.get(_fold((folder, shape)), ())
        if len(candidates) > self.checks_left:
            return UNCHECKED
        self.checks_left -= len(candidates)
        prefix = re.escape(folder + '/') if folder else ''
        pattern = prefix + ''.join(_TOKENS.get(piece) or re.escape(piece) for piece in pieces)
        exact, any_case = re.compile(pattern), re.compile(pattern, re.IGNORECASE)
        if any(exact.fullmatch(entry) for entry in candidates):
            return None
        return CASE_ONLY if any(any_case.fullmatch(entry) for entry in candidates) else NOT_IN_ZIP

    def lookup(self, target: str, match: str):
        """``None`` when found, the missing reason, or ``UNCHECKED``."""
        folder, _, name = target.rpartition('/')
        tile_name = _tile_name(name) if match == TILES else None
        if tile_name is not None:
            return self._tiles(folder, tile_name)
        if match == FRAME:
            match = SEQUENCE if _frame_digits(name) else EXACT
        key = sequence_key(target) if match == SEQUENCE else None
        if key is not None:
            if key in self.sequences:
                return None
            return CASE_ONLY if _fold(key) in self.sequences_folded else NOT_IN_ZIP
        if target in self.exact:
            return None
        return CASE_ONLY if fold_key(target) in self.folded else NOT_IN_ZIP


def _reason(item: ExternalPath, index: Optional[_Index], blend_path: str):
    path = item.path
    if path.startswith('//'):
        if index is None:
            return NOT_UPLOADED
        target = join(blend_path, path[2:])
        return OUTSIDE if target is None else index.lookup(target, item.match)
    if path.startswith(('/', '\\')) or _DRIVE.match(path):
        return ABSOLUTE
    return NOT_UPLOADED if index is None else NOT_RELATIVE


def _first_missing(item: ExternalPath, index: Optional[_Index], blend_path: str, deadline: Deadline):
    """``(path, reason)`` of the first missing element of an ``ELEMENTS`` strip, or ``(path, None)``."""
    for element in item.elements:
        deadline.check()
        reason = _reason(ExternalPath(element, item.kind, EXACT), index, blend_path)
        if reason is not None:
            return element, reason
    return item.path, None


def resolve_external(paths: List[ExternalPath], entries: Optional[Iterable[str]], blend_path: str,
                     limits: ReaderLimits = ReaderLimits(), deadline: Deadline = NO_DEADLINE) -> dict:
    """``external_files``, ``missing_files``, ``missing_more`` and ``unchecked`` (SC-RD-7)."""
    index = None if entries is None or not paths else _Index(entries, limits, deadline)
    missing, unchecked = [], 0
    for item in paths:
        deadline.check()
        if item.packed:
            continue  # refused by ``outside_files``, not a file to look for
        if item.match == ELEMENTS:
            path, reason = _first_missing(item, index, blend_path, deadline)
        else:
            path, reason = item.path, _reason(item, index, blend_path)
        if reason is UNCHECKED:
            unchecked += 1
        elif reason is not None:
            missing.append({'path': path, 'kind': item.kind, 'reason': reason})
    return {
        'external_files': len(paths),
        'missing_files': missing[:MAX_MISSING],
        'missing_more': max(len(missing) - MAX_MISSING, 0),
        'unchecked': unchecked,
    }
