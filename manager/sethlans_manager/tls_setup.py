# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
TLS certificate setup and configuration for the Sethlans Manager.

Handles BYO certificate loading, self-signed certificate generation,
and SSL context construction.  Reads ``[tls]`` from the settings file
(:func:`shared.settings_file.settings_path`). The self-signed pair lives
in the manager's identity folder when frozen
(:func:`shared.frozen_paths.get_identity_dir`); from source in
``SETHLANS_MANAGER_DATA_DIR`` when set, else ``MANAGER_DIR`` -- see
:mod:`sethlans_manager.state_dir`.
"""

import logging
import os
import platform
import stat
import sys
from pathlib import Path

from sethlans_manager.cert_utils import (
    CertificateError,
    generate_self_signed_cert,
    get_cert_fingerprint,
    load_and_validate_cert,
)
from sethlans_manager.state_dir import source_data_dir
from shared.frozen_paths import get_identity_dir, is_frozen
from shared.owner_only_restore import restore_owner_only
from shared.settings_file import read_settings, settings_path
from shared.tls_utils import build_ssl_context  # noqa: F401

logger = logging.getLogger(__name__)


def _warn_if_byo_key_exposed(key_path: Path) -> None:
    """Warn (never raise, never change anything) about a bring-your-own key.

    Issue #578: the key belongs to the operator, who may share it with other
    services, so its permissions are not ours to change. On POSIX one warning
    is logged when others can access it or its group can write it (a
    group-readable key, such as 0640, is common and does not warn). Windows
    ACLs are not inspected.
    """
    if platform.system() == 'Windows':
        return
    try:
        mode = os.stat(str(key_path)).st_mode
    except OSError:
        return
    if mode & 0o027:
        logger.warning(
            "TLS key %s: others can access it or its group can write it (mode %o); "
            "Sethlans does not change a key you supply. "
            "Consider: chmod 600 %s",
            key_path, stat.S_IMODE(mode), key_path,
        )


def get_config_file_path() -> Path:
    """Return the settings file path (the file ``config_loader`` reads).

    Delegates to :func:`shared.settings_file.settings_path`, the only
    resolver of ``sethlans.ini``.
    """
    return settings_path()


def get_tls_config(manager_dir: Path, strict: bool = False):
    """Read BYO cert/key paths from env vars or the settings file [tls].

    Returns (cert_file, key_file) -- both None if not configured.
    ``manager_dir`` is unused; it is kept so every TLS helper takes the
    same arguments. With ``strict`` only one of the two being set raises
    ``ValueError`` (the launcher, issue #347) instead of the warning and the
    fall back to the self-signed pair.
    """
    cert_file = os.getenv('SETHLANS_TLS_CERT_FILE')
    key_file = os.getenv('SETHLANS_TLS_KEY_FILE')

    if cert_file and key_file:
        return (cert_file, key_file)

    try:
        config = read_settings(get_config_file_path())
        if not cert_file and config.has_option('tls', 'cert_file'):
            cert_file = config.get('tls', 'cert_file') or None
        if not key_file and config.has_option('tls', 'key_file'):
            key_file = config.get('tls', 'key_file') or None
    except Exception as e:
        print(
            f"[WARNING] Could not read TLS config: {e}", file=sys.stderr,
        )

    if bool(cert_file) != bool(key_file):
        configured = 'cert_file' if cert_file else 'key_file'
        missing = 'key_file' if cert_file else 'cert_file'
        if strict:
            raise ValueError(
                f"TLS {configured} is set but {missing} is not; both "
                f"(SETHLANS_TLS_CERT_FILE / SETHLANS_TLS_KEY_FILE or [tls] "
                f"cert_file / key_file) must be set for a custom certificate"
            )
        print(
            f"[WARNING] TLS {configured} is set but {missing} is not. "
            f"Both must be provided for a custom certificate. "
            f"Falling back to self-signed cert.",
            file=sys.stderr,
        )
        return (None, None)

    return (cert_file, key_file)


def get_tls_dir(dev_mode: bool, manager_dir: Path, project_root: Path):
    """Return the TLS directory path based on mode.

    ``SETHLANS_TLS_DATA_DIR`` wins in every mode.
    Frozen mode: <identity dir>/tls/ -- the settings folder's
                 ``manager/tls``; it never moves with the data folder
    Dev mode:    <project_root>/temp/dev-tls/
    Prod mode:   <state dir>/tls/ -- ``SETHLANS_MANAGER_DATA_DIR`` when
                 set (the Docker image: /data/tls), else <manager_dir>/tls/
    """
    env_override = os.getenv('SETHLANS_TLS_DATA_DIR')
    if env_override:
        p = Path(env_override)
        if not p.is_absolute():
            raise ValueError(
                f"SETHLANS_TLS_DATA_DIR must be an absolute path, "
                f"got: {env_override}"
            )
        return p
    if is_frozen():
        return get_identity_dir('manager') / 'tls'
    if dev_mode:
        return project_root / 'temp' / 'dev-tls'
    return source_data_dir(manager_dir) / 'tls'


def setup_certificates(dev_mode, manager_dir, project_root):
    """Generate or load TLS certificates.

    Returns (cert_path, key_path, cert).
    Raises ``CertificateError`` on validation failure.

    The self-signed key Sethlans generates is made owner-only
    (``shared.owner_only_restore``); where that fails one warning is logged.
    A bring-your-own key is never changed (issue #578); on POSIX a warning is
    logged when others can access it or its group can write it.
    """
    byo_cert_file, byo_key_file = get_tls_config(manager_dir)

    if byo_cert_file and byo_key_file:
        cert_path = Path(byo_cert_file)
        key_path = Path(byo_key_file)
        cert = load_and_validate_cert(cert_path, key_path)
        _warn_if_byo_key_exposed(key_path)
        return (cert_path, key_path, cert)

    tls_dir = get_tls_dir(dev_mode, manager_dir, project_root)
    cert_path = tls_dir / 'cert.pem'
    key_path = tls_dir / 'key.pem'

    first_generation = not cert_path.exists()
    if first_generation:
        generate_self_signed_cert(cert_path, key_path)

    cert = load_and_validate_cert(cert_path, key_path)
    restore_owner_only(key_path)  # after the load: a key that can be read never stops the start (#934)

    if first_generation:
        fingerprint = get_cert_fingerprint(cert)
        logger.info("TLS cert fingerprint: %s", fingerprint)

    return (cert_path, key_path, cert)


# Re-export CertificateError for callers that imported it via tls_setup.
__all__ = [
    'CertificateError',
    'build_ssl_context',
    'get_config_file_path',
    'get_tls_config',
    'get_tls_dir',
    'setup_certificates',
]
