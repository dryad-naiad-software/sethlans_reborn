# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The write check (UP-BLD-3, hard rules): before the first build and after the load test the real per-user Unreal
folders, the engine's own folders and any artists' projects folder are listed (names, sizes, times; no file is
opened) and, on Windows, ``HKCU\\Software\\Epic Games`` is exported. Only the listed exceptions may change."""
import os
import subprocess
from pathlib import Path

from tools.unreal_plugin_builder import procs
from tools.unreal_plugin_builder.errors import BuildFailed

REGISTRY_KEY = r"HKCU\Software\Epic Games"
REGISTRY_SUBKEY = r"Software\Epic Games"
ENGINE_CACHE = ("Engine", "Saved", "UnrealBuildTool", "Cache")
ENGINE_UBT_RUNS = ("Engine", "Intermediate", "UbtRuns")


def default_roots(platform, engine_root, extra=(), environ=os.environ, home=None) -> list:
    """``[(folder, depth)]``; depth ``None`` is a full walk."""
    home = Path(home) if home else Path.home()
    engine = Path(engine_root) / "Engine"
    if platform == "Win64":
        local, roaming = Path(environ.get("LOCALAPPDATA", home / "AppData/Local")), Path(
            environ.get("APPDATA", home / "AppData/Roaming"))
        epic = Path(environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Epic"
        roots = [(local / "UnrealEngine", None), (roaming / "Unreal Engine", None), (local / "UnrealBuildTool", None),
                 (local / "Sethlans", None), (home / ".nuget", 2), (home / ".dotnet", None),
                 (home / "Documents" / "Unreal Projects", 2), (epic / "UnrealBuildAccelerator", 2), (epic / "Zen", 2)]
    else:
        roots = [(home / ".config" / "Epic", None), (home / ".config" / "Unreal Engine", None),
                 (home / ".epic", 3), (home / ".dotnet", 2), (home / ".nuget", 2),
                 (home / ".local" / "share" / "sethlans", None), (home / "Documents" / "Unreal Projects", 2)]
    roots += [(engine / "Saved", None), (engine / "Intermediate", None), (engine / "Plugins" / "Marketplace", 2)]
    return roots + [(Path(p), 2) for p in extra]


def _walk(root, depth, out):
    try:
        entries = list(os.scandir(root))
    except OSError:
        return
    for entry in entries:
        try:
            st = os.lstat(entry.path)  # not entry.stat(): a listing's folder times can be stale on Windows
            is_dir = entry.is_dir(follow_symlinks=False)
        except OSError:
            continue
        out[entry.path] = (st.st_mtime_ns, 0 if is_dir else st.st_size, is_dir)
        if is_dir and (depth is None or depth > 1):
            _walk(entry.path, None if depth is None else depth - 1, out)


def snapshot(roots) -> dict:
    """``{path: (mtime_ns, size, is_dir)}`` of every watched folder and what is in it."""
    snap = {}
    for root, depth in roots:
        if os.path.isdir(root):
            snap[str(root)] = (os.stat(root).st_mtime_ns, 0, True)
            _walk(root, depth, snap)
    return snap


def _key_exists() -> bool:
    import winreg  # Windows only
    try:
        winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_SUBKEY).Close()
    except FileNotFoundError:
        return False
    except OSError as exc:  # not "missing": the answer is unknown
        raise BuildFailed(f"the registry key {REGISTRY_KEY} could not be checked: {exc}") from exc
    return True


def export_registry(dest, run=subprocess.run, key_exists=_key_exists):
    """The bytes of the exported key; ``None`` when the key does not exist. A failed export of a key that exists is
    ``BuildFailed``: the check would otherwise read it as unchanged."""
    reg = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "reg.exe")
    try:
        done = run([reg, "export", REGISTRY_KEY, str(dest), "/y"], capture_output=True, timeout=60)
        failure = (done.stdout or b"") + (done.stderr or b"")
    except (OSError, subprocess.SubprocessError) as exc:
        done, failure = None, str(exc).encode()
    if done is not None and done.returncode == 0 and Path(dest).is_file():
        return Path(dest).read_bytes()
    if not key_exists():
        return None
    raise BuildFailed(f"the registry key {REGISTRY_KEY} could not be exported: "
                      f"{failure.decode('utf-8', errors='replace').strip()}")


def _norm(path) -> str:
    return os.path.normcase(os.path.abspath(path))


def _is_ancestor_or_self(path, target) -> bool:
    return target == path or target.startswith(path + os.sep)


def _own_zen_record(path, work, read) -> bool:
    """A record under ``Epic/Zen/States`` whose bytes name this run's work folder."""
    if os.path.basename(os.path.dirname(path)) != "States" or "zen" not in _norm(path).casefold():
        return False
    try:
        text = read(path).decode("utf-8", errors="replace").replace("\\\\", "\\")  # a JSON record doubles backslashes
    except OSError:
        return False
    return procs.names_path(text, work)


def changes(before, after, engine_root, work, read=lambda p: Path(p).read_bytes()) -> list:
    """What changed between two snapshots, less the allowed exceptions: new or changed files under the engine's
    UnrealBuildTool cache, the folder time of ``UbtRuns`` (and the folders above those two), and Zen's records for
    this run's work folder (and their ``States`` folder)."""
    cache = _norm(Path(engine_root).joinpath(*ENGINE_CACHE))
    runs = _norm(Path(engine_root).joinpath(*ENGINE_UBT_RUNS))
    found = []
    for path in sorted(set(before) | set(after)):
        if before.get(path) == after.get(path):
            continue
        key, is_dir = _norm(path), (after.get(path) or before.get(path))[2]
        if path in after and (key.startswith(cache + os.sep) or (is_dir and _is_ancestor_or_self(key, cache))):
            continue
        if path in after and is_dir and _is_ancestor_or_self(key, runs):
            continue
        if path in after and not is_dir and _own_zen_record(path, work, read):
            continue
        if path in after and is_dir and os.path.basename(path).casefold() == "states" and any(
                _own_zen_record(p, work, read) for p in after if os.path.dirname(p) == path and not after[p][2]):
            continue
        found.append(f"{'added' if path not in before else 'removed' if path not in after else 'changed'}: {path}")
    return found


class Watch:
    """The before-and-after check of one run."""

    def __init__(self, platform, engine_root, work, extra=(), environ=os.environ, home=None, run=subprocess.run):
        self.platform, self.engine_root, self.work, self.run = platform, engine_root, Path(work), run
        self.roots = default_roots(platform, engine_root, extra, environ, home)
        self.folder = self.work / "watch"
        self.before = self.registry_before = None

    def start(self) -> None:
        self.folder.mkdir(exist_ok=True)
        self.before = snapshot(self.roots)
        self.registry_before = self._registry("before")

    def _registry(self, label):
        return export_registry(self.folder / f"epic-{label}.reg", self.run) if self.platform == "Win64" else None

    def finish(self) -> list:
        """The forbidden changes since ``start`` (an empty list when there are none)."""
        found = changes(self.before, snapshot(self.roots), self.engine_root, self.work)
        if self._registry("after") != self.registry_before:
            found.append(f"changed: registry key {REGISTRY_KEY}")
        return found
