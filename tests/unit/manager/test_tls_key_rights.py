# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#934: the rights of the manager's self-made TLS key never stop a start that can read it."""
import logging
import subprocess
from pathlib import Path

import pytest

from sethlans_manager import tls_setup
from sethlans_manager.cert_utils import CertificateError, generate_self_signed_cert
from shared import owner_only_acl
from tests.unit.shared._data_folder_helpers import WINDOWS, override_owner


@pytest.fixture(scope="module")
def pair(tmp_path_factory):
    """One self-made pair for the module: making a 4096-bit key takes a while."""
    folder = tmp_path_factory.mktemp("pair")
    generate_self_signed_cert(folder / "cert.pem", folder / "key.pem")
    return (folder / "cert.pem").read_bytes(), (folder / "key.pem").read_bytes()


@pytest.fixture
def key(tmp_path, monkeypatch, mocker, pair):
    """The manager's own ``key.pem``, copied back: every account may read it."""
    (tmp_path / "cert.pem").write_bytes(pair[0])
    path = tmp_path / "key.pem"
    path.write_bytes(pair[1])
    if WINDOWS:
        subprocess.run(["icacls", str(path), "/grant", "*S-1-1-0:R"], check=True, capture_output=True)
    else:
        path.chmod(0o644)
    monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(tmp_path))
    mocker.patch.object(tls_setup, "get_tls_config", return_value=(None, None))
    return path


def _setup():
    return tls_setup.setup_certificates(False, Path("unused"), Path("unused"))


def test_the_key_is_owner_only_after_a_start_without_a_program(key, mocker):
    """#934: the same rights as before the change, and no program is started for them."""
    run = mocker.patch("subprocess.run")
    _setup()
    assert owner_only_acl.verify_owner_only(key)
    run.assert_not_called()


def test_a_readable_key_of_another_account_is_one_warning(key, mocker, caplog):
    """#934: this ended the start with a traceback."""
    mocker.patch("shared.owner_only_restore._is_root", return_value=False)
    override_owner(mocker, "is_owned_by_current_user", {key: False})
    assert _setup()[1] == key
    warnings = [record.getMessage() for record in caplog.records if record.levelno >= logging.WARNING]
    assert len(warnings) == 1 and "belongs to another account" in warnings[0]


def test_a_key_that_cannot_be_read_stops_with_a_reason(key, mocker):
    """#934: ``run_manager`` and the container take this error and say why."""
    real = Path.read_bytes
    mocker.patch.object(Path, "read_bytes", autospec=True,
                        side_effect=lambda p: (_ for _ in ()).throw(PermissionError("denied")) if p == key else real(p))
    with pytest.raises(CertificateError, match="private key at"):
        _setup()
