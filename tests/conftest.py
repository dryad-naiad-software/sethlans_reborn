# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Top-level test fixtures shared across all test stages.
"""
import os

import pytest

from shared.proxy_trust import SECRET_ENV
from tests._tmp_folders import pytest_runtest_makereport  # noqa: F401 - hook


@pytest.fixture(scope='session', autouse=True)
def _manager_log_file(tmp_path_factory):
    """The manager's file log of this session goes to a per-run temporary folder (#442).

    pytest-django runs ``django.setup()`` before any conftest, so
    ``workers.apps.ready`` has already applied ``logging_config.LOGGING``
    with the checkout's ``manager/logs/manager.log`` (a 5 MB rotating
    file). A full run writes about that much, so a later run rolled the
    file over mid-test, which fails on Windows while another handle holds
    it open. Here the ``file`` handler of the same settings dict points at
    a fresh file that never rolls over (``maxBytes`` 0: a test that keeps
    an older handler on the same file cannot trip a rename) and the config
    is applied again (``dictConfig`` closes the old handlers). Not
    restored, so teardown logging stays out of the checkout too. Yields
    the log file's path.

    That first ``django.setup()`` still makes ``manager/logs/`` and opens
    ``manager.log`` there (an empty file on a fresh checkout); nothing is
    written to it.
    """
    from sethlans_manager import logging_config
    log_file = tmp_path_factory.mktemp('manager-logs') / 'manager.log'
    logging_config.LOGGING['handlers']['file'].update(filename=log_file, maxBytes=0)
    logging_config.configure()
    yield log_file


@pytest.fixture(autouse=True)
def _no_real_screen_read(monkeypatch):
    """No in-process test reads the real screen marks (DXGI outputs, DRM connectors).

    The worker's card checks and card pages read which card drives a screen
    (``cards.screens``). On a machine whose real card shares a fake card's
    PCI address, the real read would add marks and warnings to any test.
    Here every mark reads as unknown; the screen tests call the real
    ``_platform_marks`` they took at import.
    """
    from sethlans_worker_agent.cards import screens
    monkeypatch.setattr(screens, '_platform_marks', lambda platform_name, inventory: None)
    yield


@pytest.fixture(scope='session', autouse=True)
def _scene_folders(tmp_path_factory):
    """Scene files and upload temporaries of this session go to a temporary folder (Blender scenes SC-UP-2/3).

    Without it, an in-process upload or the start sweep's upload-folder
    step would use the source tree's ``manager/scenes`` and
    ``manager/upload-tmp``. A test may still point either elsewhere with the
    ``settings`` fixture.
    """
    # Set on the settings themselves, not with ``override_settings``: its holder would hide
    # ``settings.SETTINGS_MODULE`` (None) for the whole session (setup mode's settings guard reads it).
    from django.conf import settings
    root = tmp_path_factory.mktemp('scene-roots')
    (root / 'upload-tmp').mkdir()  # the settings make it at import; Django needs it to exist
    saved = settings.SCENE_ROOT, settings.FILE_UPLOAD_TEMP_DIR, settings.LARGE_PICTURE_ROOT
    settings.SCENE_ROOT, settings.FILE_UPLOAD_TEMP_DIR = root / 'scenes', str(root / 'upload-tmp')
    settings.LARGE_PICTURE_ROOT = root / 'large-pictures'  # #873
    try:
        yield
    finally:
        settings.SCENE_ROOT, settings.FILE_UPLOAD_TEMP_DIR, settings.LARGE_PICTURE_ROOT = saved


@pytest.fixture
def isolated_worker_identity(tmp_path, monkeypatch):
    """The worker's ``config.json`` (and its lock) live in a temporary folder, never in the real profile.

    The worker's identity keys (machine id, worker uuid, name request) are written by heartbeats and
    enrollment code paths, so any in-process worker test that reaches them needs this. Yields the folder.
    """
    folder = tmp_path / 'worker-identity'
    monkeypatch.setenv('SETHLANS_WORKER_DATA_DIR', str(folder))
    yield folder


@pytest.fixture(autouse=True)
def _no_proxy_secret():
    """The per-start proxy secret (issue #420) is written into ``os.environ`` by launcher code
    (``proxy_trust.ensure_secret``); no test inherits one, and none leaves one behind.

    ``monkeypatch.delenv`` on an absent key records nothing, so the pop runs on both sides."""
    os.environ.pop(SECRET_ENV, None)
    yield
    os.environ.pop(SECRET_ENV, None)
