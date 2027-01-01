# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for ``sethlans_manager.logging_config``.

Verifies the shape of the ``LOGGING`` dict, that ``configure()`` applies
it via ``logging.config.dictConfig``, that repeat calls are idempotent,
and that ``LOGS_DIR`` is created at import time.
"""

import importlib
import logging
from pathlib import Path
from unittest.mock import patch

import pytest

from sethlans_manager import logging_config


def test_logging_dict_shape():
    """The exported ``LOGGING`` dict has the expected top-level structure.

    Covers the regression we were trying to fix: ``mail_admins`` must NOT
    appear as a handler, because we control the dict now and Django's
    ``DEFAULT_LOGGING`` bootstrap is disabled.
    """
    cfg = logging_config.LOGGING

    assert cfg['version'] == 1
    assert 'formatters' in cfg
    assert 'handlers' in cfg
    assert 'loggers' in cfg

    # The whole reason we're here — no mail_admins handler.
    assert 'mail_admins' not in cfg['handlers']

    # Our expected handlers are present.
    assert 'console' in cfg['handlers']
    assert 'file' in cfg['handlers']
    # #895: the same text encoding on every system, and no text that stops a line from being written.
    assert (cfg['handlers']['file']['encoding'], cfg['handlers']['file']['errors']) == ('utf-8', 'backslashreplace')


def test_configure_applies_dictconfig():
    """``configure()`` calls ``dictConfig`` once with the ``LOGGING`` dict."""
    with patch.object(
        logging_config.logging.config, 'dictConfig',
    ) as mock_dict_config:
        logging_config.configure()

    mock_dict_config.assert_called_once_with(logging_config.LOGGING)


def test_configure_idempotent(monkeypatch, _manager_log_file):
    """Calling ``configure()`` twice does not raise, and root still works.

    ``dictConfig`` replaces the existing handlers on each call with a
    fresh set built from the dict — no accumulation, no errors. The file
    handler stays on the session's log file, without rollover (#442): an
    earlier test that reloaded ``logging_config`` left its own path and
    the 5 MB limit in the dict.
    """
    file_handler = logging_config.LOGGING['handlers']['file']
    monkeypatch.setitem(file_handler, 'filename', _manager_log_file)
    monkeypatch.setitem(file_handler, 'maxBytes', 0)
    logging_config.configure()
    logging_config.configure()  # Must not raise.

    root = logging.getLogger()
    # Root logger ('') has both console and file handlers per the config.
    handler_classes = {type(h).__name__ for h in root.handlers}
    assert 'StreamHandler' in handler_classes
    assert 'RotatingFileHandler' in handler_classes


def test_suite_file_log_is_outside_the_checkout(_manager_log_file):
    """#442: under the suite the manager's file log is a per-run temporary file, never the
    checkout's ``manager/logs/manager.log``, whose 5 MB rollover mid-run failed tests on Windows;
    and it never rolls over, so two handlers on the file cannot trip a rename."""
    handlers = [
        handler
        for name in ('', 'workers', 'django')
        for handler in logging.getLogger(name).handlers
        if isinstance(handler, logging.FileHandler)
    ]
    assert {Path(handler.baseFilename) for handler in handlers} == {_manager_log_file}
    assert [handler.maxBytes for handler in handlers] == [0] * len(handlers)
    assert not _manager_log_file.is_relative_to(logging_config.BASE_DIR)

    logging.getLogger('workers').info('issue 442 marker line')
    for handler in logging.getLogger('workers').handlers:
        handler.flush()
    assert b'issue 442 marker line' in _manager_log_file.read_bytes()  # the handler uses the locale encoding


def test_logs_dir_created(tmp_path, monkeypatch):
    """Reloading the module with a patched data dir creates ``LOGS_DIR``."""
    fake_data_root = tmp_path / "manager-data"

    # Patch both the is_frozen signal and the data-dir resolver so the
    # module thinks it's running in frozen mode and should write logs
    # under our tmp_path.
    import shared.frozen_paths as frozen_paths
    monkeypatch.setattr(frozen_paths, 'is_frozen', lambda: True)
    monkeypatch.setattr(
        frozen_paths, 'get_data_dir', lambda app: fake_data_root,
    )

    reloaded = importlib.reload(logging_config)
    try:
        expected = fake_data_root / 'logs'
        assert reloaded.LOGS_DIR == expected
        assert expected.is_dir()
    finally:
        # Restore real module state so later tests see the correct
        # LOGS_DIR / LOGGING dict.
        importlib.reload(logging_config)


@pytest.mark.parametrize("value, expected", [
    (None, 'DEBUG'), ('WARNING', 'WARNING'), (' warning ', 'WARNING'), ('ERROR', 'ERROR'),
    ('LOUD', 'DEBUG'), ('', 'DEBUG'), ('30', 'DEBUG'),
], ids=['unset', 'warning', 'warning-any-case', 'error', 'invalid', 'empty', 'number'])
def test_console_log_level(value, expected):
    """The launcher caps the manager's console log (its start-up log file) with
    SETHLANS_CONSOLE_LOG_LEVEL; unset or invalid keeps DEBUG and never raises."""
    assert logging_config.console_log_level(value) == expected


@pytest.mark.parametrize("value, console", [(None, 'DEBUG'), ('WARNING', 'WARNING'), ('nonsense', 'DEBUG')],
                         ids=['default', 'warning', 'invalid'])
def test_console_level_env_changes_only_the_console_handler(monkeypatch, value, console):
    """SETHLANS_CONSOLE_LOG_LEVEL sets the console handler; the file handler and
    the DJANGO_LOG_LEVEL loggers stay as they were."""
    try:
        with monkeypatch.context() as env:  # undone before the restoring reload
            env.setenv('DJANGO_LOG_LEVEL', 'INFO')
            if value is None:
                env.delenv(logging_config.CONSOLE_LOG_LEVEL_ENV, raising=False)
            else:
                env.setenv(logging_config.CONSOLE_LOG_LEVEL_ENV, value)
            cfg = importlib.reload(logging_config).LOGGING
        assert cfg['handlers']['console']['level'] == console
        assert cfg['handlers']['file']['level'] == 'DEBUG'
        for name in ('', 'workers', 'django', 'django.request'):
            assert cfg['loggers'][name]['level'] == 'INFO'
    finally:
        importlib.reload(logging_config)


@pytest.fixture(autouse=True)
def _restore_root_handlers():
    """Snapshot and restore root-logger handlers around each test.

    ``configure()`` mutates the root logger globally; without this the
    idempotent-call test would leak handlers into sibling tests.
    """
    root = logging.getLogger()
    prev = list(root.handlers)
    yield
    root.handlers = prev
