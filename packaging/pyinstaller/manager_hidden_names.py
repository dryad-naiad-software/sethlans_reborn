# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Modules the manager bundle names one by one (hidden imports).

``manager.spec`` collects whole packages itself and adds ``HIDDEN_NAMES``.

Imported by module name from ``packaging/pyinstaller`` (like
``version_info``), so it must stay free of PyInstaller and project
imports.
"""

# Explicit hidden imports for packages with lazy loading
LAZY_PACKAGES = [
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
MYSQL = [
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
SETUP_MODE = [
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
BLENDER_SOURCES = [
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

# The scene reader's child (run_manager --read-scene): the frozen manager runs
# itself with the flag. run_manager.py reaches it statically
# (run_manager_flags -> shared.blend_reader.launch -> the package);
# zstd-compressed .blend files need the 3.14 stdlib compression.zstd and its
# _zstd extension (imported inside a function since #432); on Windows the
# child imports its Job check (shared.win_job, shared.win_job_check) inside a
# function. Naming them keeps them in the bundle if analysis misses one
# (a missing name is logged as "Hidden import ... not found").
SCENE_READER = [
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
PILLOW_CODECS = [
    'PIL.JpegImagePlugin',
    'PIL.PngImagePlugin',
    'PIL.TiffImagePlugin',
    'PIL.BmpImagePlugin',
    'PIL.TgaImagePlugin',
    'PIL.ExifTags',
]

# The second step at sign-in: the QR picture and the encrypted secret.
# workers.services.second_step imports them, so collect_submodules('workers')
# leads to them; naming them keeps them in the bundle if that collection
# ever fails (a missing name is logged as "Hidden import ... not found").
SECOND_STEP = [
    'segno',
    'cryptography.fernet',
    'cryptography.hazmat.primitives.kdf.hkdf',
]

HIDDEN_NAMES = [
    *LAZY_PACKAGES,
    *MYSQL,
    *SETUP_MODE,
    *BLENDER_SOURCES,
    *SCENE_READER,
    *PILLOW_CODECS,
    *SECOND_STEP,
]
