# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""A loopback Caddy with a throwaway manager-style certificate (Blender add-on spec, chunk 0, item 1).

The certificate comes from the manager's own generator
(``shared.cert_utils.generate_self_signed_cert``: RSA 4096, self-signed) and
the site block copies the manager Caddyfile's TLS lines (``protocols tls1.2
tls1.3``, HTTP/1.1 only, ``admin off``, ``auto_https off``). Caddy listens on
loopback only (``bind 127.0.0.1 ::1``), answers ``GET /probe`` with ``ok``
and logs every request to an access log, so the probe can count the
requests that reached it. Caddy's own config and data folders are put under
the scratch folder.
"""

import socket
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
START_SECONDS = 15


def free_port():
    """A free TCP port on 127.0.0.1."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def make_cert(folder):
    """``(cert, key, sha256 hex)`` made by the manager's certificate generator."""
    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from shared.cert_utils import generate_self_signed_cert, get_cert_fingerprint, load_and_validate_cert

    folder = Path(folder)
    cert, key = folder / "cert.pem", folder / "key.pem"
    generate_self_signed_cert(cert, key)
    return cert, key, get_cert_fingerprint(load_and_validate_cert(cert, key))


def caddyfile(port, cert, key, access_log, binds="127.0.0.1 ::1"):
    """The Caddyfile text; paths are quoted as the manager's template quotes them."""
    return (
        "{\n    admin off\n    auto_https off\n    servers {\n        protocols h1\n    }\n}\n\n"
        f":{port} {{\n"
        f"    bind {binds}\n"
        f'    tls "{Path(cert).as_posix()}" "{Path(key).as_posix()}" {{\n'
        "        protocols tls1.2 tls1.3\n    }\n"
        f'    log {{\n        output file "{Path(access_log).as_posix()}"\n    }}\n'
        '    respond /probe "ok" 200\n'
        "    respond 404\n}\n"
    )


def wait_for_port(port, proc, deadline):
    """True once 127.0.0.1:``port`` accepts a connection; False when Caddy exits or time runs out."""
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            return False
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.1)
    return False


class CaddyTarget:
    """``with CaddyTarget(caddy_exe, folder, env) as target:`` -> ``target.port``, ``.fingerprint``, ``.hits()``."""

    def __init__(self, caddy, folder, env):
        self.caddy, self.folder, self.env = Path(caddy), Path(folder), dict(env)
        self.port = self.fingerprint = self.proc = None
        self.binds = None
        self.access_log = self.folder / "access.log"

    def __enter__(self):
        self.folder.mkdir(parents=True, exist_ok=True)
        cert, key, self.fingerprint = make_cert(self.folder)
        for binds in ("127.0.0.1 ::1", "127.0.0.1"):  # some hosts have no IPv6 loopback
            self.port = free_port()
            config = self.folder / "Caddyfile"
            config.write_text(caddyfile(self.port, cert, key, self.access_log, binds), encoding="utf-8")
            log = open(self.folder / ("caddy-%s.log" % binds.count(":")), "w", encoding="utf-8")
            self.proc = subprocess.Popen([str(self.caddy), "run", "--config", str(config), "--adapter", "caddyfile"],
                                         env=self.env, cwd=self.folder, stdout=log, stderr=subprocess.STDOUT)
            log.close()
            if wait_for_port(self.port, self.proc, time.monotonic() + START_SECONDS):
                self.binds = binds
                return self
            self._stop()
        raise RuntimeError("Caddy did not start; see %s" % self.folder)

    def hits(self):
        """Requests for ``/probe`` in the access log so far."""
        if not self.access_log.is_file():
            return 0
        return sum('"uri":"/probe"' in line for line in self.access_log.read_text(encoding="utf-8").splitlines())

    def _stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
        self.proc = None

    def __exit__(self, *exc):
        self._stop()
        return False
