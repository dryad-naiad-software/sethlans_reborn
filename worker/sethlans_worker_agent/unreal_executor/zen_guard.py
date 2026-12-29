# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Zen/DDC data-path guard (Unreal foundation FR-UE-24).

A project or overlay ini that configures Zen or a DDC data path is
refused, because UE can **delete** the worker user's DDC: a
``[Zen.AutoLaunch] DataPath`` in a project ini becomes the default data
path and UE then migrates "from '<old>' to '<new>'. Old location will be
deleted."

``scan_project_config(project_dir)`` runs after working-copy
materialization and before any UE launch (FR-UE-2 step 4a). It reads
**every** ``*.ini`` anywhere in the working copy (``Config/**``,
``Saved/Config/**``, ``Plugins/**/Config``, ``Platforms/**/Config``, ...),
walking without following links; only the folder of the Python packages that
Unreal installs is left out (``pip_packages``, #799). Each file is UTF-8 (optional BOM), or
UTF-16 when a BOM says so. The guard **fails closed** on a file that
cannot be decoded, that contains NUL, or that contains a character
Python treats as a line break but UE does not (``\\x0b``, ``\\x0c``,
``\\x1c``-``\\x1e``, ``\\x85``, U+2028, U+2029); lines are split exactly as
UE splits them (CR, LF, CRLF). Section names and keys compare
case-insensitively, after stripping an ini array prefix (``+``, ``-``,
``.``, ``!``) from the key. Refused entries (``ZEN_DDC_INI_RULES``):

1. **any** key in a section named ``Zen`` or ``Zen.<anything>`` (data
   path, port, ``ExtraArgs=--clean``, ...);
2. in a section whose name ends with ``DerivedDataBackendGraph``, any key
   whose value contains ``Path=``, ``EnvPathOverride=``,
   ``CommandLineOverride=`` or ``EditorOverrideSetting=``;
3. ``GlobalLocalDDCPath``, ``GlobalSharedDDCPath`` or ``GlobalS3DDCPath``
   in ``[/Script/UnrealEd.EditorSettings]`` (registry-backed in 5.8; extras);
4. ``LocalDerivedDataCache`` or ``SharedDerivedDataCache`` in
   ``[/Script/UnrealEd.EditorSettings]`` with any value other than the
   empty forms UE writes itself (``(Path="")``, ``(Path=)``, ``()``, empty;
   whitespace and case ignored). Fail closed, no ``Path=`` parsing).

Every file is looked at twice (#771): line by line as above, and as Unreal reads
it (``ini_text.parse``: joined lines, dropped comments and braces, decoded quoted
values). An entry that either way finds is refused, so the second reading only
adds to the first. ``Config/ConfigRedirects.ini`` of the project gives sections
and keys other names while Unreal loads the config (``ConfigCacheIni.cpp``,
``InitializeConfigRemap``, 5.8.4): an entry whose new name is one of the above
is refused too, whatever value it would get.

The files are never rewritten (they are part of the pinned project). A
hit is a content failure (job ERROR) with ``zen_ddc_guard=FAILED``.

The same scan refuses any ``*.ini``, ``.uproject`` or ``.uplugin`` that
contains the text ``D3D12 Adapter`` (``adapter_marker``: it could fake the
adapter log lines the card check reads). On a system that is given the
project's Windows values it also refuses the other log lines the worker reads, and
its limit for the configuration of one project is lower. Windows renders such
projects, so there every finding of ``adapter_marker``, and a section name too long
to check, is this computer's refusal (``REFUSED``) and does not end the job for the
farm. The Zen/DDC hits, and an ini file that is too large or cannot be decoded, are
the project's everywhere.
"""
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Tuple

from sethlans_worker_agent.project_archive import fs_safe
from sethlans_worker_agent.unreal_executor import adapter_marker, ini_text, pip_packages
from sethlans_worker_agent.unreal_executor.ini_text import decode_ini
from sethlans_worker_agent.unreal_executor.outcomes import MACHINE, PROJECT

MAX_INI_BYTES = 16 * 1024 * 1024
_ARRAY_PREFIXES = '+-.!'
_GRAPH_VALUE_MARKERS = ('path=', 'envpathoverride=', 'commandlineoverride=', 'editoroverridesetting=')
_UE_LINE_BREAK = re.compile(r'\r\n|\r|\n')
_FORBIDDEN_CHARS = re.compile('[\x00\x0b\x0c\x1c\x1d\x1e\x85  ]')

# (kind, section, keys): 'zen' = section Zen or Zen.*; 'keys' = exact section, any value;
# 'path_keys' = exact section, any value but UE's own empty forms; 'graph' = section suffix.
ZEN_DDC_INI_RULES: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ('zen', 'zen', ()),
    ('graph', 'deriveddatabackendgraph', ()),
    # Registry-backed in 5.8 (EditorSettings.h:69, 76); kept as extras.
    ('keys', '/script/unrealed.editorsettings', ('globallocalddcpath', 'globalsharedddcpath', 'globals3ddcpath')),
    # The config keys that do redirect a DDC (EditorSettings.h:83, 90; BaseEngine.ini:2866,
    # 2868) and outrank -LocalDataCachePath/-SharedDataCachePath (FileSystemCacheStore.cpp:3043-3057). UE
    # itself writes LocalDerivedDataCache=(Path="") on every launch, so only UE's empty forms are allowed.
    ('path_keys', '/script/unrealed.editorsettings', ('localderiveddatacache', 'sharedderiveddatacache')),
)
# The only values UE writes itself (iso3 farm profile). Anything else is refused: UE reads Path= with
# FParse::Value (boundary and quote rules, CString.h:726-778), which a regex here would only approximate,
# so decoys such as (XPath="",Path="\host\share") must not be parsed, only refused (review N1).
UE_EMPTY_DDC_VALUES = frozenset({'(path="")', '(path=)', '()', ''})
REDIRECTS = 'config/configredirects.ini'      # below the project folder, folded; Unreal reads no other of a project
# How a section line of each rule looks in a folded text without braces, the only thing Unreal drops inside a name.
_GUARDED_SECTIONS = tuple({'zen': f'[{name}', 'graph': f'{name}]'}.get(kind, f'[{name}]')
                          for kind, name, _keys in ZEN_DDC_INI_RULES)


def _not_ue_empty(value: str) -> bool:
    """True unless ``value`` (whitespace removed, case-folded) is one of ``UE_EMPTY_DDC_VALUES``."""
    return ''.join(value.split()).casefold() not in UE_EMPTY_DDC_VALUES


@dataclass(frozen=True)
class GuardHit:
    relpath: str
    section: str
    key: str


@dataclass(frozen=True)
class ZenGuardResult:
    hits: Tuple[GuardHit, ...] = ()
    error: str = ''
    files: Tuple[str, ...] = field(default_factory=tuple)
    kind: str = MACHINE  # RT-12: only a content refusal is the project's (set explicitly), never a default

    @property
    def ok(self) -> bool:
        return not self.hits and not self.error

    @property
    def summary(self) -> str:
        return 'zen_ddc_guard=ok' if self.ok else 'zen_ddc_guard=FAILED'

    @property
    def message(self) -> str:
        if self.error:
            return self.error
        if not self.hits:
            return ''
        hit = self.hits[0]
        return (f"Project config sets a Zen/DDC data path ({hit.relpath}: [{hit.section}] {hit.key}); "
                "farm renders refuse it because Unreal may delete the worker user's DDC.")


def _refused(section: str, key: str, value: str) -> bool:
    lowered = ini_text.folded(section)
    for kind, name, keys in ZEN_DDC_INI_RULES:
        if kind == 'zen' and (lowered == name or lowered.startswith(name + '.')):
            return True
        if kind == 'keys' and lowered == name and key in keys:
            return True
        if kind == 'path_keys' and lowered == name and key in keys and _not_ue_empty(value):
            return True
        if kind == 'graph' and lowered.endswith(name):
            folded = value.lower()
            if any(marker in folded for marker in _GRAPH_VALUE_MARKERS):
                return True
    return False


def _names_a_guarded_section(text: str) -> bool:
    """Cheap, and never false for a text in which Unreal finds a section of a rule."""
    folded = text.replace('{', '').replace('}', '').lower()
    return any(name in folded for name in _GUARDED_SECTIONS)


def _redirected(line: ini_text.IniLine) -> bool:
    """Whether this line of a ``ConfigRedirects.ini`` gives something the name of a refused entry.

    The value that name gets stands in another file, so it is taken as one no rule accepts."""
    if ini_text.folded(line.section) == 'sectionnameremap':  # the section gets any of its keys
        return any(_refused(line.value, name, '(path=x)') for _kind, _section, names in ZEN_DDC_INI_RULES
                   for name in names or ('',))
    section, other_section, key = line.value.partition(':')
    if not other_section:
        section, key = line.section, line.value
    return _refused(section, key.lower(), '(path=x)')


def _as_unreal_reads_it(text: str, relpath: str) -> List[GuardHit]:
    redirects = relpath.lower() == REDIRECTS
    if not redirects and not _names_a_guarded_section(text):
        return []
    return [GuardHit(relpath, line.section, line.command + line.key) for line in ini_text.parse(text)
            if _refused(line.section, line.key.lower(), line.value) or redirects and _redirected(line)]


def _place(hit: GuardHit) -> Tuple[str, str]:
    return ini_text.folded(hit.section), hit.key.lstrip(_ARRAY_PREFIXES).strip(' \t').lower()


def scan_ini_text(text: str, relpath: str) -> List[GuardHit]:
    """Hits in one decoded ini: those of the plain lines, then what only Unreal's own reading shows.

    Raises ``ini_text.SectionTooLong``.
    """
    hits = _line_hits(text, relpath)
    seen = {_place(hit) for hit in hits}
    return hits + [hit for hit in _as_unreal_reads_it(text, relpath) if _place(hit) not in seen]


def _line_hits(text: str, relpath: str) -> List[GuardHit]:
    """Hits in the lines as they stand there (split on CR/LF only, as UE does)."""
    hits: List[GuardHit] = []
    section = ''
    for raw in _UE_LINE_BREAK.split(text):
        line = raw.strip(' \t')
        if not line or line[0] in ';#':
            continue
        if line.startswith('[') and line.endswith(']'):
            section = ini_text.section_name(line[1:-1].strip(' \t'))
            continue
        if '=' not in line:
            continue
        raw_key, value = line.split('=', 1)
        key = raw_key.strip(' \t').lstrip(_ARRAY_PREFIXES).strip(' \t').lower()
        if _refused(section, key, value):
            hits.append(GuardHit(relpath=relpath, section=section, key=raw_key.strip(' \t')))
    return hits


def _read(path: Path, relpath: str):
    """``(text, error)`` for one ini file; ``error`` is a content refusal, an ``OSError`` propagates."""
    with open(fs_safe.long_path(path), 'rb') as handle:  # an OSError is the caller's: this machine, not the content
        raw = handle.read(MAX_INI_BYTES + 1)
    try:
        text = decode_ini(raw)
    except UnicodeDecodeError:
        return None, f"Project config file {relpath} cannot be decoded; farm renders refuse it (Zen/DDC guard)."
    if _FORBIDDEN_CHARS.search(text):
        return None, (f"Project config file {relpath} contains NUL or a non-CR/LF line break; "
                      "farm renders refuse it (Zen/DDC guard).")
    return text, ''


def scan_project_config(project_dir) -> ZenGuardResult:
    """FR-UE-24 over every ``*.ini`` under ``project_dir``."""
    project_dir = Path(project_dir)
    try:
        listing = pip_packages.walk_project(project_dir)
    except OSError as exc:
        return ZenGuardResult(error=f"Project config could not be checked for Zen/DDC paths ({exc}).", kind=MACHINE)
    files = sorted(rel for rel in listing.files if rel.lower().endswith('.ini'))
    try:
        return _scan_files(project_dir, listing, files)
    except OSError as exc:
        return ZenGuardResult(error=f"Project config could not be read for the Zen/DDC check ({exc}).", kind=MACHINE)


def _check_ini(text: str, rel: str) -> Tuple[List[GuardHit], str]:
    """``(hits, error)`` for one decoded ini file."""
    try:
        error = adapter_marker.check_text(text, rel)   # a faked D3D12 adapter line (card selection)
        return ([], error) if error else (scan_ini_text(text, rel), '')
    except ini_text.SectionTooLong:
        return [], f"Project config file {rel} has a section name that is too long to check."


def _scan_files(project_dir: Path, listing, files) -> ZenGuardResult:
    hits: List[GuardHit] = []
    error = adapter_marker.too_much(listing.files)
    if error:
        return ZenGuardResult(error=error, kind=adapter_marker.kind())
    for rel in files:
        if listing.files[rel].st_size > MAX_INI_BYTES:
            return ZenGuardResult(error=f"Project config file {rel} is too large to check (Zen/DDC guard).",
                                  kind=PROJECT)
        text, error = _read(project_dir.joinpath(*rel.split('/')), rel)
        if error:
            return ZenGuardResult(error=error, kind=PROJECT)
        found, error = _check_ini(text, rel)
        if error:
            return ZenGuardResult(error=error, kind=adapter_marker.kind())
        hits.extend(found)
    error = adapter_marker.check_json_files(project_dir, listing.files, _read, MAX_INI_BYTES)
    if error:
        return ZenGuardResult(error=error, kind=adapter_marker.kind())
    return ZenGuardResult(hits=tuple(hits), files=tuple(files), kind=PROJECT)
