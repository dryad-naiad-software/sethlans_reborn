# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bring-your-own TLS pair in the manager Caddyfile (issue #347): a configured pair
outside the manager data folder is served as it is; anything unsafe is refused."""

from __future__ import annotations

import pytest

from sethlans_manager.caddy_template import render_manager_caddyfile


def _render(data_dir, cert, key, **extra):
    return render_manager_caddyfile(
        public_tls_port=8443, loopback_plaintext_port=8089, waitress_public_port=8090,
        waitress_internal_port=8088, cert_path=cert, key_path=key, manager_data_dir=data_dir, **extra)


@pytest.fixture
def pair(tmp_path):
    """A pair in a folder with a space, outside the data folder."""
    folder = tmp_path / "My Certs"
    folder.mkdir()
    cert, key = folder / "c.pem", folder / "k.pem"
    cert.write_text("C", encoding="utf-8")
    key.write_text("K", encoding="utf-8")
    data = tmp_path / "data"
    data.mkdir()
    return data, cert, key


def test_external_pair_outside_data_dir_is_served_quoted(pair):
    """#347: the Caddyfile names the configured files, spaces and all, in one quoted token."""
    data, cert, key = pair
    text = _render(data, cert, key, external_tls=True)
    assert f'tls "{cert}" "{key}" {{' in text


def test_self_signed_pair_outside_data_dir_is_still_refused(pair):
    """#347: only a configured pair is exempt from the containment check."""
    data, cert, key = pair
    with pytest.raises(ValueError, match="inside the manager data dir"):
        _render(data, cert, key)


@pytest.mark.parametrize("make", [
    pytest.param(lambda p: "relative/c.pem", id="relative"),
    pytest.param(lambda p: p / "absent.pem", id="missing"),
    pytest.param(lambda p: p, id="folder"),
])
def test_external_cert_must_be_an_absolute_existing_file(pair, make):
    """#347: the setting is named in the error; no silent fallback."""
    data, cert, key = pair
    with pytest.raises(ValueError, match="cert_path"):
        _render(data, make(cert.parent), key, external_tls=True)


@pytest.mark.parametrize("name", ["a\"b.pem", "a{b}.pem", "a#b.pem"])
def test_external_path_with_caddyfile_characters_is_refused(pair, name):
    """#347: a character that could break out of the quoted token is refused (the others, \n and \r, can't be
    made into a file name on every platform; the shared check is covered in test_caddy_template)."""
    data, cert, key = pair
    try:
        bad = cert.parent / name
        bad.write_text("C", encoding="utf-8")
    except OSError:
        pytest.skip("file system refuses this name")
    with pytest.raises(ValueError, match="cert_path"):
        _render(data, bad, key, external_tls=True)
