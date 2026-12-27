# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Caddy serves the bring-your-own certificate the manager reports (issue #347)."""

from __future__ import annotations

import hashlib
import os
import ssl
import subprocess
import time
from pathlib import Path

from launcher import caddy_wiring
from sethlans_manager.caddy_template import render_manager_caddyfile
from shared.cert_utils import generate_self_signed_cert
from tests.integration.manager.setup_mode.caddy_front import (
    caddy_binary_or_skip, spare_ports, start_with_new_ports,
)


def _der_fingerprint(cert: Path) -> str:
    return hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))).hexdigest()


def _log(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def _served_certificate(port: int, proc, stderr_path: Path) -> str:
    """The PEM Caddy presents on ``port``, once it listens."""
    deadline = time.monotonic() + 30
    while True:
        if proc.poll() is not None:
            raise RuntimeError(f"Caddy exited {proc.returncode}\n{_log(stderr_path)}")
        try:
            return ssl.get_server_certificate(("127.0.0.1", port), timeout=2)
        except OSError:
            if time.monotonic() > deadline:
                raise TimeoutError(f"Caddy did not answer on {port}\n{_log(stderr_path)}")
            time.sleep(0.1)


def _serve_once(binary: Path, folder: Path, env: dict) -> str:
    """Run Caddy from the launcher's template on new ports; the certificate it presents (#767)."""
    public, loopback, upstream, internal = spare_ports(4, ())
    kwargs = caddy_wiring._template_kwargs(8443)
    kwargs.update(public_tls_port=public, loopback_plaintext_port=loopback,
                  waitress_public_port=upstream, waitress_internal_port=internal)
    caddyfile = folder / "Caddyfile"
    caddyfile.write_text(render_manager_caddyfile(**kwargs), encoding="utf-8", newline="\n")
    stderr_path = folder / "caddy.stderr.log"
    with open(stderr_path, "wb") as err:
        proc = subprocess.Popen(  # nosec B603 - fixed argv
            [str(binary), "run", "--config", str(caddyfile), "--adapter", "caddyfile"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        try:
            return _served_certificate(public, proc, stderr_path)
        finally:
            proc.terminate()
            proc.wait(timeout=10)


def test_caddy_serves_the_byo_certificate_the_manager_pins(tmp_path, monkeypatch):
    """#347: with a pair outside the data folder in the settings, the certificate on the wire has the
    fingerprint the manager reports (setup_certificates' pair, hashed as the enroll envelope does)."""
    binary = caddy_binary_or_skip()
    settings = tmp_path / "settings"
    settings.mkdir()
    byo_cert, byo_key = tmp_path / "My Certs" / "c.pem", tmp_path / "My Certs" / "k.pem"
    generate_self_signed_cert(byo_cert, byo_key)
    (settings / "sethlans.ini").write_text(
        f"[tls]\ncert_file = {byo_cert}\nkey_file = {byo_key}\n", encoding="utf-8")
    monkeypatch.setenv("SETHLANS_SETTINGS_DIR", str(settings))
    monkeypatch.setenv("SETHLANS_SETTINGS_FILE", str(settings / "sethlans.ini"))
    monkeypatch.setenv("SETHLANS_TLS_DATA_DIR", str(tmp_path / "own-tls"))
    for name in ("SETHLANS_TLS_CERT_FILE", "SETHLANS_TLS_KEY_FILE"):
        monkeypatch.delenv(name, raising=False)

    from sethlans_manager.tls_setup import setup_certificates
    from shared.cert_utils import get_cert_fingerprint
    manager_pair = setup_certificates(False, Path("."), Path("."))
    reported = get_cert_fingerprint(manager_pair[2])

    home = tmp_path / "caddy-home"
    home.mkdir()
    env = {**os.environ, "APPDATA": str(home), "XDG_CONFIG_HOME": str(home), "XDG_DATA_HOME": str(home)}
    served = start_with_new_ports(lambda: _serve_once(binary, tmp_path, env))

    assert hashlib.sha256(ssl.PEM_cert_to_DER_cert(served)).hexdigest() == reported
    assert reported == _der_fingerprint(byo_cert)
