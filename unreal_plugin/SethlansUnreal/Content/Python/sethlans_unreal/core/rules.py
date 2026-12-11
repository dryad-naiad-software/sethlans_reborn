# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Mirrors of the farm's rules for Unreal data (UP-PF-1, UP-UI-7, UP-ZIP-2).

Each mirror accepts and refuses exactly what its original does and returns
the same normalized value; a refusal is a ``ValueError`` (the text may
differ).  Originals: ``shared/unreal/validation.py`` (``validate_object_path``,
``validate_uproject_relpath``), ``shared/unreal/builds.py`` (``parse_build``),
``shared/unreal/unc.py`` (``fold_component``, ``UncPath``, ``validate_unc_dir``,
``shares_match``) and ``shared/unreal/share_paths.py`` (``validate_share_relpath``).
A unit test runs the same cases through both.  The zip entry name rules are
the shared ``zip_names`` module's.  Standard library only.
"""

import re
import unicodedata
from dataclasses import dataclass

UNC_MIN_LENGTH = 5
UNC_MAX_LENGTH = 1024
REL_MAX_LENGTH = 512
REL_MAX_COMPONENTS = 20
MAX_COMPONENT_LENGTH = 255

# The plugin every farm launch needs on in the .uproject itself (UP-PF-E17); the worker runs with this plugin off.
FARM_PLUGINS = ("MovieRenderPipeline",)
# Plugins MovieRenderPipeline.uplugin enables itself (UE 5.8.4); SequencerScripting.uplugin enables PythonScriptPlugin.
VIA_MOVIE_RENDER_PIPELINE = ("EditorScriptingUtilities", "LevelSequenceEditor", "SequencerScripting",
                             "PythonScriptPlugin")

_HOST = re.compile(r'^[A-Za-z0-9](?:[A-Za-z0-9.-]{0,252}[A-Za-z0-9])?\Z', re.ASCII)
_DRIVE = re.compile(r'^[A-Za-z]:', re.ASCII)
_FORBIDDEN_CHARS = frozenset('<>:"|?*')
_SHORT_NAME = re.compile(r'~\d')
_BAD_CATEGORIES = frozenset({'Cc', 'Cf', 'Co', 'Cn', 'Zl', 'Zp'})
_ADMIN_SHARE = re.compile(r'^(?:[A-Za-z]\$|admin\$|ipc\$|pipe|mailslot)\Z', re.IGNORECASE)
_DEVICE_NAME = re.compile(r'^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])\Z', re.IGNORECASE)

OBJECT_PATH_RE = r'^/[A-Za-z0-9_]+(?:/[A-Za-z0-9_\-]+)+(?:\.[A-Za-z0-9_\-]+)?$'
OBJECT_PATH_MAX = 512
UPROJECT_MAX = 260
_UPROJECT_FILE = re.compile(r'[A-Za-z][A-Za-z0-9_]{0,63}\.uproject', re.ASCII)
_UPROJECT_DIR = re.compile(r'[A-Za-z0-9_][A-Za-z0-9 _.\-]{0,127}', re.ASCII)
_BUILD = re.compile(r'^(\d{1,3})\.(\d{1,3})\.(\d{1,4})-(\d{1,12})\Z', re.ASCII)


def validate_object_path(value):
    """Validate a UE object path such as ``/Game/Maps/Main.Main``; returns it."""
    if not isinstance(value, str) or len(value) > OBJECT_PATH_MAX:
        raise ValueError(f"object path must be a string of at most {OBJECT_PATH_MAX} characters")
    if re.fullmatch(OBJECT_PATH_RE, value, re.ASCII) is None:
        raise ValueError(f"{value!r} is not a valid Unreal object path (e.g. /Game/Maps/Main.Main)")
    return value


def validate_uproject_relpath(value):
    """Validate the ``.uproject`` path inside an archive: 1-3 parts, the last ``<Name>.uproject``."""
    if not isinstance(value, str) or not 1 <= len(value) <= UPROJECT_MAX:
        raise ValueError(f"uproject_path must be 1-{UPROJECT_MAX} characters")
    if '\\' in value or value.startswith('/'):
        raise ValueError("uproject_path must be relative and '/'-separated")
    parts = value.split('/')
    if len(parts) > 3:
        raise ValueError("uproject_path may have at most 3 components")
    for part in parts[:-1]:
        if part in ('.', '..') or part.endswith((' ', '.')) or not _UPROJECT_DIR.fullmatch(part):
            raise ValueError(f"uproject_path directory {part!r} is invalid")
    if not _UPROJECT_FILE.fullmatch(parts[-1]):
        raise ValueError("uproject_path must end with <Name>.uproject (letters, digits, '_')")
    return value


@dataclass(frozen=True)
class EngineBuild:
    """A build such as ``5.8.4-58902052``."""

    major: int
    minor: int
    patch: int
    changelist: int

    @property
    def series(self):
        return (self.major, self.minor)

    def __str__(self):
        return f"{self.major}.{self.minor}.{self.patch}-{self.changelist}"


def parse_build(value):
    """Parse a build string; the changelist must be above 0 and the spelling canonical (no leading zeros)."""
    if not isinstance(value, str):
        raise ValueError("build must be a string")
    match = _BUILD.match(value)
    if match is None:
        raise ValueError(f"build {value!r} does not match MAJOR.MINOR.PATCH-CHANGELIST")
    major, minor, patch, changelist = (int(part) for part in match.groups())
    if changelist <= 0:
        raise ValueError(f"build {value!r} has changelist 0 (source build)")
    parsed = EngineBuild(major, minor, patch, changelist)
    if str(parsed) != value:
        raise ValueError(f"build {value!r} is not in canonical form (leading zeros)")
    return parsed


def editor_build(engine_version):
    """The text before the first ``+``: ``"5.8.4-58902052+++UE5+Release-5.8"`` gives ``"5.8.4-58902052"``."""
    return engine_version.split('+', 1)[0]


def fold_component(part):
    """Length-preserving case fold, per character, as NTFS compares (``ß`` stays ``ß``)."""
    out = []
    for ch in part:
        upper = ch.upper()
        out.append(upper if len(upper) == 1 else ch)
    return ''.join(out)


@dataclass(frozen=True)
class UncPath:
    """A validated UNC path: ``\\\\host\\share[\\rest...]``."""

    host: str
    share: str
    rest: tuple = ()

    @property
    def canonical(self):
        """Two backslashes, the lowercase host, then the other components."""
        return '\\\\' + '\\'.join((self.host.lower(), self.share) + self.rest)

    def components(self):
        """Host, share and rest components, case-folded per character."""
        return tuple(fold_component(part) for part in (self.host, self.share) + self.rest)

    def __str__(self):
        return self.canonical


def _check_unc_text(path):
    if not isinstance(path, str):
        raise ValueError("UNC path must be a string")
    if not UNC_MIN_LENGTH <= len(path) <= UNC_MAX_LENGTH:
        raise ValueError(f"UNC path length must be {UNC_MIN_LENGTH}-{UNC_MAX_LENGTH} characters")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in path):
        raise ValueError("UNC path contains a control character")
    if '/' in path:
        raise ValueError("UNC path contains a forward slash")
    if _DRIVE.match(path):
        raise ValueError("drive-letter paths are not allowed, use a UNC path")
    if not path.startswith('\\\\') or path.startswith('\\\\\\'):
        raise ValueError("UNC path must start with exactly two backslashes")


def _check_component(part):
    if part in ('.', '..'):
        raise ValueError(f"component {part!r} is not allowed")
    if any(ch in _FORBIDDEN_CHARS for ch in part):
        raise ValueError(f"component {part!r} contains one of <>:\"|?*")
    if part.endswith((' ', '.')) or part.startswith(' '):
        raise ValueError(f"component {part!r} starts with a space or ends with a space or a dot")
    if _SHORT_NAME.search(part):
        raise ValueError(f"component {part!r} looks like an 8.3 short name")
    if any(unicodedata.category(ch) in _BAD_CATEGORIES for ch in part):
        raise ValueError(f"component {part!r} contains an invisible or control character")
    if not unicodedata.is_normalized('NFC', part):
        raise ValueError(f"component {part!r} is not NFC-normalized")


def validate_unc_dir(path):
    """Validate a share root; a single trailing backslash is stripped.  Returns an ``UncPath``."""
    if isinstance(path, str) and path.endswith('\\') and not path.endswith('\\\\'):
        path = path[:-1]
    _check_unc_text(path)
    parts = path[2:].split('\\')
    if not _HOST.match(parts[0]):
        raise ValueError(f"host {parts[0]!r} is not a valid host name or address")
    if len(parts) < 2:
        raise ValueError("UNC path has no share component")
    if any(part == '' for part in parts[1:]):
        raise ValueError("UNC path has an empty component")
    for part in parts[1:]:
        _check_component(part)
    if _ADMIN_SHARE.match(parts[1]):
        raise ValueError(f"share {parts[1]!r} is an administrative or IPC share")
    return UncPath(host=parts[0], share=parts[1], rest=tuple(parts[2:]))


def shares_match(a, b):
    """True when both are non-empty valid share roots with equal case-folded components."""
    if not a or not b:
        return False
    try:
        return validate_unc_dir(a).components() == validate_unc_dir(b).components()
    except ValueError:
        return False


def _is_device_name(component):
    return bool(_DEVICE_NAME.match(component.split('.', 1)[0].rstrip(' ')))


def _check_rel_text(value):
    if not isinstance(value, str):
        raise ValueError("share-relative path must be a string")
    if not 1 <= len(value) <= REL_MAX_LENGTH:
        raise ValueError(f"share-relative path length must be 1-{REL_MAX_LENGTH} characters")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in value):
        raise ValueError("share-relative path contains a control character")
    for prefix in ('\\\\', '//'):
        if value.startswith(prefix) or value.replace('\\', '/').startswith(prefix):
            raise ValueError("share-relative path must not be a UNC or device path")
    if _DRIVE.match(value):
        raise ValueError("share-relative path must not start with a drive letter")


def _check_rel_component(part):
    if part == '':
        raise ValueError("share-relative path has an empty component")
    if part in ('.', '..'):
        raise ValueError(f"component {part!r} is not allowed")
    if len(part) > MAX_COMPONENT_LENGTH:
        raise ValueError(f"a component is longer than {MAX_COMPONENT_LENGTH} characters")
    _check_component(part)
    if _is_device_name(part):
        raise ValueError(f"component {part!r} is a reserved Windows device name")


def validate_share_relpath(value, *, kind, suffix=None):
    """Validate a path relative to the share root; returns the ``/``-separated form.

    ``kind`` is ``'file'`` or ``'dir'``; ``suffix`` (for a file) is required
    of the last component, case-insensitively, with a name before it.
    """
    if kind not in ('file', 'dir'):
        raise ValueError(f"kind must be 'file' or 'dir', not {kind!r}")
    _check_rel_text(value)
    normalized = value.replace('\\', '/')
    if normalized.startswith('/'):
        raise ValueError("share-relative path must not be absolute")
    parts = normalized.split('/')
    if not 1 <= len(parts) <= REL_MAX_COMPONENTS:
        raise ValueError(f"share-relative path must have 1-{REL_MAX_COMPONENTS} components")
    for part in parts:
        _check_rel_component(part)
    if kind == 'file' and suffix:
        last = parts[-1]
        if not last.lower().endswith(suffix.lower()) or len(last) <= len(suffix):
            raise ValueError(f"file name must end with {suffix!r}")
    return normalized
