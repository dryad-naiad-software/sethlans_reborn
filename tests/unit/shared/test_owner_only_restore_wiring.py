# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Requirement: each program's start gives its own secret files their owner-only rights back."""
import pytest


@pytest.fixture
def settings_dir(tmp_path, monkeypatch):
    folder = tmp_path / "settings"
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(folder))
    for name in ("SETHLANS_SETTINGS_FILE", "SETHLANS_MANAGER_DATA_DIR", "SETHLANS_WORKER_DATA_DIR",
                 "SETHLANS_WORKER_TLS_DATA_DIR"):
        monkeypatch.delenv(name, raising=False)
    return folder


def test_the_manager_restores_its_settings_file_and_secret_key(settings_dir, mocker):
    """Requirement: sethlans.ini and manager/secret_key."""
    import run_manager

    restored = mocker.patch("shared.owner_only_restore.restore_owner_only")
    run_manager._restore_file_rights()
    assert [call.args[0] for call in restored.call_args_list] == [
        settings_dir / "sethlans.ini", settings_dir / "manager" / "secret_key"]


def test_the_launcher_restores_the_settings_file_before_it_reads_it(tmp_path, mocker):
    """Requirement: the launcher reads sethlans.ini first, also where only a worker runs; its own folders
    setup and logs are put right (#939) before the record of children in setup is used."""
    from launcher import run_launcher

    order = mocker.Mock()
    mocker.patch.object(run_launcher, "get_data_dir", return_value=tmp_path)
    mocker.patch.object(run_launcher, "ensure_owner_only_dir")
    mocker.patch.object(run_launcher, "_INSTANCE_LOCK", None)
    mocker.patch.object(run_launcher, "acquire_single_instance_lock", return_value=tmp_path / "lock")
    mocker.patch.object(run_launcher, "_prepare_logs", order.logs)
    mocker.patch.object(run_launcher, "restore_settings_file", order.restore)
    mocker.patch.object(run_launcher, "restore_owner_only_dir", order.folder)
    mocker.patch.object(run_launcher.leftovers, "take_over", order.take_over)
    run_launcher._take_lock()
    assert [call[0] for call in order.mock_calls][:5] == ["logs", "restore", "folder", "folder", "take_over"]
    assert [call.args[0] for call in order.folder.call_args_list] == [tmp_path / "setup", tmp_path / "logs"]


@pytest.mark.parametrize("own_certificate", [False, True])
def test_the_worker_restores_only_the_key_it_made(settings_dir, tmp_path, mocker, own_certificate):
    """Requirement: a key the administrator supplies keeps its rights."""
    from sethlans_worker_agent import tls_setup

    given = (tmp_path / "cert.pem", tmp_path / "key.pem") if own_certificate else (None, None)
    mocker.patch.object(tls_setup, "get_tls_config", return_value=given)
    for name in ("generate_self_signed_cert", "load_and_validate_cert", "check_cert_expiry_warning",
                 "_write_fingerprint_file"):
        mocker.patch.object(tls_setup, name)
    mocker.patch.object(tls_setup, "get_cert_fingerprint", return_value="a" * 64)
    mocker.patch.object(tls_setup, "_ui_cert_fingerprint", "")
    restored = mocker.patch.object(tls_setup, "restore_owner_only")
    tls_setup.setup_certificates()
    expected = [] if own_certificate else [tls_setup.get_tls_dir() / "key.pem"]
    assert [call.args[0] for call in restored.call_args_list] == expected


def test_the_worker_restores_its_config(mocker):
    """Requirement: config.json holds the worker's token."""
    from sethlans_worker_agent import agent, config_store

    class Stop(Exception):
        pass

    mocker.patch.object(agent.port_check, "check_or_exit", return_value=True)
    mocker.patch("sethlans_worker_agent.tls_setup.setup_certificates", side_effect=Stop)
    restored = mocker.patch.object(agent, "restore_owner_only")
    with pytest.raises(Stop):
        agent._run_setup_phase()
    restored.assert_called_once_with(config_store.user_config_path())
