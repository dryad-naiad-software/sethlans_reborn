# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""The launcher's Caddy serves the certificate the manager reports (issue #347)."""

from __future__ import annotations

import pytest

from launcher import caddy_wiring


@pytest.fixture
def world(monkeypatch, mocker, settings_dir, tmp_path):
    """Isolated TLS folder and settings; certificate generation is spied on."""
    for name in ("SETHLANS_TLS_CERT_FILE", "SETHLANS_TLS_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(tmp_path / "tls"))
    settings_dir.mkdir()
    gen = mocker.patch("shared.cert_utils.generate_self_signed_cert")
    byo = tmp_path / "My Certs"
    byo.mkdir()
    return settings_dir, gen, byo / "c.pem", byo / "k.pem"


def _ini(settings_dir, cert, key):
    (settings_dir / "sethlans.ini").write_text(
        f"[tls]\ncert_file = {cert}\nkey_file = {key}\n", encoding="utf-8")


def test_env_pair_is_the_pair_caddy_gets(world, monkeypatch):
    """#347: the env pair reaches the template kwargs, flagged external, and no certificate is made."""
    _settings, gen, cert, key = world
    monkeypatch.setenv("SETHLANS_TLS_CERT_FILE", str(cert))
    monkeypatch.setenv("SETHLANS_TLS_KEY_FILE", str(key))
    kwargs = caddy_wiring._template_kwargs(8443)
    assert (kwargs["cert_path"], kwargs["key_path"], kwargs["external_tls"]) == (cert, key, True)
    gen.assert_not_called()


def test_ini_pair_is_the_pair_caddy_gets(world):
    """#347: the [tls] pair from the settings file the manager reads."""
    settings, gen, cert, key = world
    _ini(settings, cert, key)
    kwargs = caddy_wiring._template_kwargs(8443)
    assert (kwargs["cert_path"], kwargs["key_path"], kwargs["external_tls"]) == (cert, key, True)
    gen.assert_not_called()


def test_without_a_pair_the_self_signed_one_is_served(world, tmp_path):
    """#347: nothing configured gives the self-signed pair as before."""
    _settings, gen, _cert, _key = world
    kwargs = caddy_wiring._template_kwargs(8443)
    assert kwargs["cert_path"] == tmp_path / "tls" / "cert.pem"
    assert kwargs["external_tls"] is False
    gen.assert_called_once()


def test_only_one_of_the_pair_fails_the_start(world, monkeypatch):
    """#347: a half-set pair is a clear error naming the settings, not a fall back to the self-signed pair."""
    _settings, gen, cert, _key = world
    monkeypatch.setenv("SETHLANS_TLS_CERT_FILE", str(cert))
    with pytest.raises(ValueError, match="key_file"):
        caddy_wiring._template_kwargs(8443)
    gen.assert_not_called()
