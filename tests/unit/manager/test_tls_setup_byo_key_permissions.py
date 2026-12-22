# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Issue #578: a bring-your-own TLS key's permissions are never changed."""

import logging
import os
import stat
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

_manager_dir = Path(__file__).resolve().parents[3] / 'manager'
if str(_manager_dir) not in sys.path:
    sys.path.insert(0, str(_manager_dir))

from sethlans_manager import tls_setup  # noqa: E402

posix_only = pytest.mark.skipif(
    os.name == 'nt', reason='POSIX file modes',
)


def _byo(tmp_path):
    cert = tmp_path / 'cert.pem'
    key = tmp_path / 'key.pem'
    cert.write_text('c')
    key.write_text('k')
    return cert, key


def _run_byo(tmp_path, system='Linux'):
    cert, key = _byo(tmp_path)
    with patch.object(tls_setup, 'get_tls_config',
                      return_value=(str(cert), str(key))), \
            patch.object(tls_setup, 'load_and_validate_cert',
                         return_value=MagicMock()), \
            patch.object(tls_setup.platform, 'system',
                         return_value=system), \
            patch.object(tls_setup, '_enforce_key_permissions') as enforce, \
            patch('subprocess.run') as run:
        result = tls_setup.setup_certificates(False, tmp_path, tmp_path)
    return key, result, enforce, run


def _warnings(caplog):
    return [r for r in caplog.records
            if r.name == tls_setup.logger.name
            and r.levelno == logging.WARNING]


def test_byo_pair_never_enforces_permissions_issue_578(tmp_path):
    key, result, enforce, run = _run_byo(tmp_path)
    assert result[1] == key
    enforce.assert_not_called()
    run.assert_not_called()


def test_byo_pair_on_windows_runs_no_icacls_issue_578(tmp_path):
    key, result, enforce, run = _run_byo(tmp_path, system='Windows')
    assert result[1] == key
    enforce.assert_not_called()
    run.assert_not_called()


@posix_only
def test_byo_key_mode_unchanged_issue_578(tmp_path):
    cert, key = _byo(tmp_path)
    os.chmod(key, 0o640)
    with patch.object(tls_setup, 'get_tls_config',
                      return_value=(str(cert), str(key))), \
            patch.object(tls_setup, 'load_and_validate_cert',
                         return_value=MagicMock()):
        tls_setup.setup_certificates(False, tmp_path, tmp_path)
    assert stat.S_IMODE(key.stat().st_mode) == 0o640


@posix_only
@pytest.mark.parametrize('mode', [0o604, 0o660], ids=['others-read', 'group-write'])
def test_byo_key_exposed_warns_once_issue_578(tmp_path, caplog, mode):
    cert, key = _byo(tmp_path)
    os.chmod(key, mode)
    with caplog.at_level(logging.WARNING, logger=tls_setup.logger.name):
        tls_setup._warn_if_byo_key_exposed(key)
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert str(key) in warnings[0].getMessage()
    assert 'chmod 600' in warnings[0].getMessage()


@posix_only
@pytest.mark.parametrize('mode', [0o600, 0o640], ids=['owner-only', 'group-read'])
def test_byo_key_not_exposed_no_warning_issue_578(tmp_path, caplog, mode):
    cert, key = _byo(tmp_path)
    os.chmod(key, mode)
    with caplog.at_level(logging.WARNING, logger=tls_setup.logger.name):
        tls_setup._warn_if_byo_key_exposed(key)
    assert _warnings(caplog) == []


def test_byo_key_windows_no_inspection_issue_578(tmp_path, caplog):
    _, key = _byo(tmp_path)
    with patch.object(tls_setup.platform, 'system', return_value='Windows'), \
            patch.object(tls_setup.os, 'stat') as stat_mock, \
            caplog.at_level(logging.WARNING, logger=tls_setup.logger.name):
        tls_setup._warn_if_byo_key_exposed(key)
    stat_mock.assert_not_called()
    assert _warnings(caplog) == []


def test_self_signed_pair_still_enforces_permissions_issue_578(tmp_path):
    with patch.object(tls_setup, 'get_tls_config',
                      return_value=(None, None)), \
            patch.object(tls_setup, 'get_tls_dir', return_value=tmp_path), \
            patch.object(tls_setup, 'generate_self_signed_cert'), \
            patch.object(tls_setup, 'load_and_validate_cert',
                         return_value=MagicMock()), \
            patch.object(tls_setup, 'get_cert_fingerprint',
                         return_value='fp'), \
            patch.object(tls_setup, '_enforce_key_permissions') as enforce:
        _, key, _ = tls_setup.setup_certificates(False, tmp_path, tmp_path)
    enforce.assert_called_once_with(key)
    assert key == tmp_path / 'key.pem'
