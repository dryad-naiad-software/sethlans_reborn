# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
PyInstaller spec file for the Sethlans Manager.

Freezes the Django WSGI manager (Waitress) into a one-dir bundle.
Usage: pyinstaller packaging/pyinstaller/manager.spec
"""

import os
import sys
from pathlib import Path
from PyInstaller.utils.hooks import (
    collect_data_files,
    collect_submodules,
)

# --- Project paths ---
SPEC_DIR = Path(SPECPATH)
PROJECT_ROOT = SPEC_DIR.parent.parent
MANAGER_DIR = PROJECT_ROOT / 'manager'
ICON_WIN = SPEC_DIR.parent / 'windows' / 'sethlans.ico'

# Import the Windows VERSIONINFO helper (issue #109). The spec file
# lives at packaging/pyinstaller/ so SPEC_DIR on sys.path makes
# ``version_info`` importable by its module name.
if str(SPEC_DIR) not in sys.path:
    sys.path.insert(0, str(SPEC_DIR))
from version_info import make_version_info  # noqa: E402
from tray_filter import QT_EXCLUDES, not_tray  # noqa: E402
from addon_datas import manager_addon_datas, unreal_plugin_datas  # noqa: E402
from ffmpeg_files import ffmpeg_entries  # noqa: E402
from licence_texts import licence_entries  # noqa: E402
from manager_datas import manager_source_datas  # noqa: E402

# collect_submodules spawns isolated subprocesses that import each module
# to walk its package tree. Our workers app's views/urls import DRF, which
# refuses to load without DJANGO_SETTINGS_MODULE and the manager source
# on sys.path — without these, the isolated import fails and the affected
# submodules (workers.urls, workers.views, workers.signals, etc.) never
# make it into the frozen bundle, producing a cascade of ModuleNotFound
# errors at runtime.
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'sethlans_manager.settings')
os.environ['PYTHONPATH'] = os.pathsep.join(
    [str(MANAGER_DIR), str(PROJECT_ROOT), os.environ.get('PYTHONPATH', '')]
).rstrip(os.pathsep)
# is_package()'s top-level check runs in THIS process (not the isolated
# subprocess), so the spec's interpreter also needs manager/ on sys.path
# to see 'workers', 'sethlans_manager', and 'shared'.
for _p in (str(MANAGER_DIR), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# --- Hidden imports: all submodules for Django apps and DRF ---
hiddenimports = []
hiddenimports += collect_submodules('workers')
hiddenimports += collect_submodules('sethlans_manager')
hiddenimports += collect_submodules('rest_framework')
hiddenimports += collect_submodules('drf_spectacular')
hiddenimports += collect_submodules('django_filters')
# Without the tray (shared.tray, shared.run_tray) and so without Qt: the
# tray is its own bundle (tray_helper.spec), and this program never imports it.
hiddenimports += collect_submodules('shared', filter=not_tray)
# whitenoise.runserver_nostatic: no-op when frozen, but Django imports every INSTALLED_APPS entry at startup.
hiddenimports += collect_submodules('whitenoise')
# Django pulls many submodules dynamically (INSTALLED_APPS models/admin,
# template-tag libraries, middleware, views, migrations, etc.). Static
# analysis only follows explicit imports and misses most of these, so
# bundle the entire django package. Bundle-size cost is acceptable for
# correctness.
hiddenimports += collect_submodules('django')

# Waitress submodules (lazy-loaded: waitress.task, waitress.wasyncore,
# waitress.channel, etc.). PyInstaller's static analysis only follows
# explicit imports and misses most of these.
hiddenimports += collect_submodules('waitress')

# Explicit hidden imports for packages with lazy loading
hiddenimports += [
    'cryptography',
    'cryptography.hazmat.primitives',
    'cryptography.hazmat.primitives.asymmetric',
    'cryptography.hazmat.primitives.hashes',
    'cryptography.hazmat.primitives.serialization',
    'cryptography.hazmat.backends',
    'cryptography.x509',
    'psutil',
    'django.db.backends.sqlite3',
    '_sqlite3',
]

# MySQL / MariaDB through PyMySQL (pure Python). sethlans_manager.mysql_driver
# calls pymysql.install_as_MySQLdb(), so Django's MySQL backend imports
# PyMySQL under the name MySQLdb; the frozen importer resolves
# MySQLdb.constants etc. through pymysql.__path__. collect_submodules('django')
# already lists the backend (only packages are imported while collecting,
# and django/db/backends/mysql/__init__.py is empty); naming it here keeps
# it in the bundle if that collection ever fails. The padding module serves
# caching_sha2_password / sha256_password over a non-TLS connection.
hiddenimports += collect_submodules('pymysql')
hiddenimports += [
    'pymysql',
    'django.db.backends.mysql',
    'django.db.backends.mysql.base',
    'cryptography.hazmat.primitives.asymmetric.padding',
]

# Setup mode (run_manager --setup). settings_setup is picked by name at run
# time through DJANGO_SETTINGS_MODULE, and setup_mode loads its submodules
# lazily, so static analysis of run_manager.py alone may not reach them.
# collect_submodules('sethlans_manager') / ('shared') list them too; naming
# them here keeps them in the bundle if that collection ever fails (a
# missing name is logged as "Hidden import ... not found").
hiddenimports += [
    'sethlans_manager.settings_base',
    'sethlans_manager.settings_setup',
    'sethlans_manager.mysql_driver',
    'sethlans_manager.db_secrets',
    'sethlans_manager.db_tls',
    'sethlans_manager.setup_mode',
    'sethlans_manager.setup_mode.entry',
    'sethlans_manager.setup_mode.urls',
    'sethlans_manager.setup_mode.middleware',
    'shared.data_folder',
    'shared.data_folder_rules',
]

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

# The scene reader's child (run_manager --read-scene, Blender scenes SC-RD-2):
# the frozen manager runs itself with the flag. run_manager.py reaches it
# statically (run_manager_flags -> shared.blend_reader.launch -> the package);
# zstd-compressed .blend files need the 3.14 stdlib compression.zstd and its
# _zstd extension (imported inside a function since #432); on Windows the child imports its Job check (shared.win_job,
# shared.win_job_check) inside a function. Naming them keeps them in the bundle if analysis misses one
# (a missing name is logged as "Hidden import ... not found").
hiddenimports += [
    'run_manager_flags',
    'shared.blend_reader',
    'shared.blend_reader.child',
    'shared.blend_reader.launch',
    'shared.win_job',
    'shared.win_job_check',
    'compression.zstd',
    '_zstd',
]

# Pillow image codec plugins for image assembly
hiddenimports += [
    'PIL.JpegImagePlugin',
    'PIL.PngImagePlugin',
    'PIL.TiffImagePlugin',
    'PIL.BmpImagePlugin',
    'PIL.TgaImagePlugin',
    'PIL.ExifTags',
]

# --- Data files: migration directories (include .py files) ---
datas = []
# Third-party + Django contrib migrations — collect_data_files handles these
# because the packages live under site-packages and PyInstaller's isolated
# subprocess can import them without pathex tweaks.
for app in [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'rest_framework.authtoken',
]:
    datas += collect_data_files(app, subdir='migrations',
                                include_py_files=True)

# Our own migrations and the built Angular web app
datas += manager_source_datas(MANAGER_DIR)

# Django and DRF template files
datas += collect_data_files('rest_framework', subdir='templates')
# Issue #724: the page of /api/docs/ and Django's page for a refused CSRF check; without them both are a 500.
datas += collect_data_files('drf_spectacular', subdir='templates')
datas += collect_data_files('django', subdir='views/templates')

# Django i18n: conf/locale .mo files are binary data, not Python, so
# collect_submodules misses them. Without these, django.setup() crashes with
# "No translation files found for default language en-us" when USE_I18N=True.
datas += collect_data_files('django', subdir='conf/locale')
for app in ['django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions']:
    datas += collect_data_files(app, subdir='locale')
datas += collect_data_files('rest_framework', subdir='locale')

# Issue #196 (same fault as #190): Django's password validator
# resource ``django/contrib/auth/common-passwords.txt.gz`` is a binary
# data file at the package root — PyInstaller's static walker copies
# ``.py`` files inside packages but NOT arbitrary non-Python resources,
# so the file is silently dropped from the bundle. At runtime
# ``CommonPasswordValidator`` resolves the resource via
# ``importlib.resources``; without this declaration ``validate_password``
# raises ``FileNotFoundError`` inside the apply pipeline's
# ``transaction.atomic()`` block and the launcher surfaces it as
# ``apply operational failure: atomic apply failed: FileNotFoundError``.
datas += collect_data_files(
    'django.contrib.auth',
    includes=['common-passwords.txt.gz'],
)

# VERSION, LICENSE and the Blender add-on source at sys._MEIPASS, where
# shared.version.get_version() and shared.blender_addon_build look when
# frozen (without VERSION the manager reports 0.0.0+unknown).
datas += manager_addon_datas(PROJECT_ROOT)

# The Unreal plugin source, its pins and any fetched build zips (UP-PKG-4).
datas += unreal_plugin_datas(PROJECT_ROOT)

# FFmpeg with its licence text and notice (issue #835). Stops the build
# unless tools/fetch_ffmpeg.py has put the pinned program in place.
ffmpeg_binaries, ffmpeg_datas = ffmpeg_entries(PROJECT_ROOT)
datas += ffmpeg_datas

# --- Runtime hooks ---
runtime_hooks = [
    str(SPEC_DIR / 'hooks' / 'hook-django.py'),
]

# --- Platform-specific console setting ---
is_windows = sys.platform == 'win32'

a = Analysis(
    [str(MANAGER_DIR / 'run_manager.py')],
    pathex=[str(MANAGER_DIR), str(PROJECT_ROOT)],
    binaries=ffmpeg_binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[str(SPEC_DIR / 'hooks')],
    hooksconfig={},
    runtime_hooks=runtime_hooks,
    excludes=QT_EXCLUDES,
    noarchive=False,
)

# Issue #903: the licence texts of Python, the packages in this bundle and the web app. A missing one stops the build.
a.datas += licence_entries((a.scripts, a.pure, a.binaries, a.datas), workpath, web_app=MANAGER_DIR / 'frontend' / 'dist')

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
    make_version_info('run_manager.exe', 'run_manager')
    if is_windows else None
)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='run_manager',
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
    upx_exclude=[Path(source).name for source, _ in ffmpeg_binaries],
    name='manager',
)
