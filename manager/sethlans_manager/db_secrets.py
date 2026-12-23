# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Docker secrets named by a ``_FILE``-suffixed environment variable.

An unset (or empty) variable means "no secret". A set one must name a
readable regular file (links are followed, as Docker and Kubernetes
secret mounts use them) of at most :data:`MAX_SECRET_BYTES` UTF-8 bytes:
anything else raises :class:`DatabaseSecretError`, so a mistyped or
unmounted path never falls back to another value. The messages name the
variable and the path, never the file's content.
"""
import logging
import os
import stat

from shared.settings_file_io import read_capped

logger = logging.getLogger(__name__)

# The same limit as ``setup_mode.answers.MAX_SECRET_BYTES``; not imported,
# so the settings load does not pull in the setup mode modules.
MAX_SECRET_BYTES = 8 * 1024
# The secret variables ``SETHLANS_DATABASE_URL`` replaces.
DB_SECRET_FILE_VARS = ("SETHLANS_DB_PASSWORD_FILE",)
# O_NONBLOCK: a FIFO must not block the open before ``fstat`` refuses it.
_OPEN_FLAGS = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
_url_warning_logged = False


class DatabaseSecretError(ValueError):
    """A ``_FILE`` variable names a path that cannot be read as a secret."""


def _read_bytes(env_var: str, file_path: str) -> bytes:
    """Up to ``MAX_SECRET_BYTES + 1`` bytes of the regular file ``file_path``."""
    not_a_file = f"{env_var} ({file_path}) is not a file"
    try:
        fd = os.open(file_path, _OPEN_FLAGS)
        try:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                raise DatabaseSecretError(not_a_file)
            return read_capped(fd, MAX_SECRET_BYTES)
        finally:
            os.close(fd)
    except OSError as exc:
        if os.path.isdir(file_path):  # Windows refuses to open a folder at all
            raise DatabaseSecretError(not_a_file) from None
        reason = exc.strerror or type(exc).__name__
        raise DatabaseSecretError(f"{env_var} ({file_path}) cannot be read: {reason}") from None


def read_secret_file(env_var: str) -> str | None:
    """The stripped content of the file ``env_var`` names; None when unset."""
    file_path = os.getenv(env_var)
    if not file_path:
        return None
    data = _read_bytes(env_var, file_path)
    if len(data) > MAX_SECRET_BYTES:
        raise DatabaseSecretError(f"{env_var} ({file_path}) is larger than {MAX_SECRET_BYTES // 1024} KiB")
    text = None
    try:
        text = data.decode("utf-8-sig")  # -sig: PowerShell 5 writes a BOM
    except UnicodeDecodeError:
        pass  # raised below: the decode error holds the file's bytes and must not be chained
    if text is None:
        raise DatabaseSecretError(f"{env_var} ({file_path}) is not UTF-8 text")
    return text.strip()


def warn_if_url_overrides_secrets() -> None:
    """Log once per process when ``SETHLANS_DATABASE_URL`` hides a set ``_FILE`` variable."""
    global _url_warning_logged
    if _url_warning_logged:
        return
    present = [name for name in DB_SECRET_FILE_VARS if os.getenv(name)]
    if present:
        _url_warning_logged = True
        logger.warning("SETHLANS_DATABASE_URL is set, so %s is ignored; the URL wins.", ", ".join(present))
