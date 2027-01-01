# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
PyInstaller spec file for the Sethlans Worker Agent.

Freezes the standalone worker into a one-dir bundle.
Usage: pyinstaller packaging/pyinstaller/worker.spec
"""

import sys
from importlib.util import find_spec
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

# --- Project paths ---
SPEC_DIR = Path(SPECPATH)
PROJECT_ROOT = SPEC_DIR.parent.parent
WORKER_DIR = PROJECT_ROOT / 'worker'
WEB_UI_STATIC = (
    WORKER_DIR / 'sethlans_worker_agent' / 'web_ui' / 'static'
)
ICON_WIN = SPEC_DIR.parent / 'windows' / 'sethlans.ico'

# Import the Windows VERSIONINFO helper (issue #109). The spec file
# lives at packaging/pyinstaller/ so SPEC_DIR on sys.path makes
# ``version_info`` importable by its module name.
if str(SPEC_DIR) not in sys.path:
    sys.path.insert(0, str(SPEC_DIR))
from driver_libs import without_driver_libraries  # noqa: E402
from licence_texts import licence_entries  # noqa: E402
from version_info import make_version_info  # noqa: E402
from tray_filter import QT_EXCLUDES, not_tray  # noqa: E402

# --- Hidden imports ---
hiddenimports = []
hiddenimports += collect_submodules('sethlans_worker_agent')
# Without the tray (shared.tray, shared.run_tray) and so without Qt: the
# tray is its own bundle (tray_helper.spec), and this program never imports it.
hiddenimports += collect_submodules('shared', filter=not_tray)

# Blender sources (official site and mirrors, release list, download with
# fallback), shared by the worker and the manager. collect_submodules('shared')
# lists them too; naming them keeps them in the bundle if that collection
# ever fails (a missing name is logged as "Hidden import ... not found").
hiddenimports += [
    'shared.blender_sources',
    'shared.blender_sources.download',
    'shared.blender_sources.errors',
    'shared.blender_sources.listing',
    'shared.blender_sources.platforms',
    'shared.blender_sources.release_cache',
    'shared.blender_sources.release_list',
    'shared.blender_sources.sources',
    'bs4',
]

# Waitress WSGI server (Phase 5 of the Waitress migration wired the
# worker's embedded web UI to Waitress). Waitress has several submodules
# PyInstaller's static import walker can miss (``waitress.task``,
# ``waitress.wasyncore``, ``waitress.adjustments``, ``waitress.parser``,
# ``waitress.utilities``). collect_submodules gives belt-and-braces
# coverage; the explicit top-level import below ensures the package
# root is resolvable even if the submodule walk returns empty on some
# platforms.
hiddenimports += collect_submodules('waitress')
hiddenimports += ['waitress']

# Explicit hidden imports for hardware detection and networking
hiddenimports += [
    'psutil',
    'requests',
    'requests.adapters',
    'urllib3',
    'tqdm',
]

# Issue #888: the time zone data for working hours in a named zone. Python looks for it by name only where the
# system has none (Windows always), so nothing imports it; PyInstaller's own hook for it brings the data files.
if find_spec('tzdata') is None:
    raise SystemExit("tzdata is not installed. Run `pip install -r worker/requirements.txt` before building the worker.")
hiddenimports += ['tzdata']

# --- Data files ---
datas = []
if WEB_UI_STATIC.exists():
    datas.append((
        str(WEB_UI_STATIC),
        'sethlans_worker_agent/web_ui/static',
    ))

# Setup rebuild FR-WK-3: Django's common-password list (BSD-3-Clause, with its
# licence notice) read by web_ui/password_rules.py. Without it every page
# password check fails, so a missing file stops the build.
COMMON_PASSWORDS = WORKER_DIR / 'sethlans_worker_agent' / 'web_ui' / 'common_passwords'
for _list_file in ('common-passwords.txt.gz', 'LICENSE.txt'):
    if not (COMMON_PASSWORDS / _list_file).is_file():
        raise SystemExit(f"Common-password list file missing: {COMMON_PASSWORDS / _list_file}")
    datas.append((str(COMMON_PASSWORDS / _list_file), 'sethlans_worker_agent/web_ui/common_passwords'))

# Blender benchmark (BM-11): the packaged BMW27 scene, with its REUSE sidecar (CC BY 4.0), and the
# licence notice in the bundle's licenses/ folder. Without the scene no device could pass its benchmark,
# so a missing file stops the build.
BENCHMARK_DIR = WORKER_DIR / 'sethlans_worker_agent' / 'benchmark'
for _bench_file in ('bmw27.blend', 'bmw27.blend.license'):
    if not (BENCHMARK_DIR / _bench_file).is_file():
        raise SystemExit(f"Benchmark scene file missing: {BENCHMARK_DIR / _bench_file}")
    datas.append((str(BENCHMARK_DIR / _bench_file), 'sethlans_worker_agent/benchmark'))
_BMW27_LICENSE = SPEC_DIR.parent / 'licenses' / 'bmw27-CC-BY-4.0.txt'
if not _BMW27_LICENSE.is_file():
    raise SystemExit(f"Licence notice missing: {_BMW27_LICENSE}")
datas.append((str(_BMW27_LICENSE), 'licenses'))

# Issue #539 / FR-VC-2: the repo-root VERSION file, read by shared.version.get_version() at
# sys._MEIPASS / 'VERSION' when frozen, so the worker can report its version in the heartbeat.
_VERSION_SRC = PROJECT_ROOT / 'VERSION'
if not _VERSION_SRC.is_file():
    raise SystemExit(f"VERSION file not found at {_VERSION_SRC}")
datas.append((str(_VERSION_SRC), '.'))

# Unreal foundation FR-UE-20: the scripts UE's embedded Python runs (prep,
# warm-up, and the preset facts, shot helpers and duplicate edits the prep
# loads by file path). They import ``unreal``, so they are data, never
# collected as modules (the directory has no __init__.py); ``job_dir`` copies
# them from ``<package>/unreal_executor/ue_scripts`` into each job directory.
UE_SCRIPTS = WORKER_DIR / 'sethlans_worker_agent' / 'unreal_executor' / 'ue_scripts'
for _ue_script in ('sethlans_prepare_queue.py', 'sethlans_warm_up.py', 'sethlans_preset_facts.py',
                   'sethlans_shots.py', 'sethlans_sequence_edits.py', 'sethlans_audio_edits.py',
                   'sethlans_audio_export.py', 'sethlans_sound_rules.py', 'sethlans_prep_copies.py',
                   'sethlans_texture_streaming.py', 'sethlans_sound_search.py', 'sethlans_whole_sounds.py'):
    if not (UE_SCRIPTS / _ue_script).is_file():
        raise SystemExit(f"Unreal script missing: {UE_SCRIPTS / _ue_script}")
    datas.append((str(UE_SCRIPTS / _ue_script), 'sethlans_worker_agent/unreal_executor/ue_scripts'))

# Issue #722: the script Blender runs to list its graphics cards. Blender needs a real file; as a module of
# the package the script is only inside the program's archive. The worker looks for it beside the package's
# modules (``__file__``), which is this folder in the bundle. Without it no card is ever found, so a missing
# file stops the build.
DETECT_GPUS = WORKER_DIR / 'sethlans_worker_agent' / 'utils' / 'detect_gpus.py'
if not DETECT_GPUS.is_file():
    raise SystemExit(f"Blender script missing: {DETECT_GPUS}")
datas.append((str(DETECT_GPUS), 'sethlans_worker_agent/utils'))

# The executor is imported lazily (executors._load_unreal_executor);
# collect_submodules above already lists it, this keeps it explicit.
hiddenimports += ['sethlans_worker_agent.unreal_executor.executor']

# --- Caddy binary ---
# Phase 5 of the worker Waitress migration introduced a Caddy front
# proxy for TLS termination. The worker supervises Caddy as a child
# process (sethlans_worker_agent.caddy_supervisor), so the frozen
# worker bundle must ship its own Caddy binary.
#
# Source path: .venv-build/caddy/caddy[.exe] — populated by
# tools/fetch_caddy.py via the CI workflows and dev-setup script.
# Destination: '.' is the bundle's contents directory: PyInstaller 6
# puts binaries in _internal/ (sys._MEIPASS), not next to run_worker,
# so it lands at _internal/caddy[.exe] (shared.frozen_paths.get_caddy_path).
# The Windows installer's worker-page firewall rule names that path.
_CADDY_NAME = 'caddy.exe' if sys.platform == 'win32' else 'caddy'
_CADDY_SRC = PROJECT_ROOT / '.venv-build' / 'caddy' / _CADDY_NAME
if not _CADDY_SRC.is_file():
    raise SystemExit(
        f"Caddy binary not found at {_CADDY_SRC}. Run "
        "`python tools/fetch_caddy.py --target-dir .venv-build/caddy` "
        "or `python tools/dev_setup.py` before building the worker."
    )
caddy_binaries = [(str(_CADDY_SRC), '.')]

# --- Platform-specific console setting ---
is_windows = sys.platform == 'win32'

a = Analysis(
    [str(WORKER_DIR / 'run_worker.py')],
    pathex=[str(WORKER_DIR), str(PROJECT_ROOT)],
    binaries=caddy_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(SPEC_DIR / 'hooks')],
    hooksconfig={},
    runtime_hooks=[],
    excludes=QT_EXCLUDES,
    noarchive=False,
)

# The worker loads the computer's graphics drivers in a child of itself; they need the computer's C++ runtime.
if sys.platform == 'linux':
    a.binaries = without_driver_libraries(a.binaries)

# Issue #903: the licence texts of Python and the packages in this bundle. Stops the build when one is missing.
a.datas += licence_entries((a.scripts, a.pure, a.binaries, a.datas), workpath)

pyz = PYZ(a.pure)

# Windows .ico only (file is absent on macOS/Linux builds); the guard
# keeps the spec cross-platform without a file-missing crash.
icon_path = str(ICON_WIN) if ICON_WIN.exists() else None

# Windows VERSIONINFO resource (issue #109). Windows-only: the
# ``make_version_info`` helper imports ``pefile`` (via PyInstaller's
# win32 versioninfo module), which is not installed on macOS/Linux
# PyInstaller deps. The misleading "no platform guard needed" comment
# was true for the EXE ``version=`` kwarg but false for the function
# call itself — calling it on non-Windows raised
# ``ModuleNotFoundError: No module named 'pefile'`` at PyInstaller
# startup. EXE() accepts ``version=None`` cleanly on every platform.
# Issue #138.
_version_resource = (
    make_version_info('run_worker.exe', 'run_worker')
    if is_windows else None
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='run_worker',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=not is_windows,
    icon=icon_path,
    version=_version_resource,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=True,
    upx_exclude=[],
    name='worker',
)
