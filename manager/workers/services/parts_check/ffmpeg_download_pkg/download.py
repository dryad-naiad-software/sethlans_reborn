# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
HTTPS download + SHA-256 verification helpers.

All HTTPS requests use the system trust store via ``requests``
defaults (``verify=True``).  ``verify=False`` is forbidden — a TLS
handshake failure is a ``download_failed``, not a fallback to HTTP.

The download helper streams the response into a destination file,
then computes the SHA-256 in a second pass.  Two-pass is intentional:
even if the writer hashes incrementally we still re-read for paranoia
since the constants live in ``constants.py`` and we want bit-perfect
matching against the on-disk archive that will be extracted.

Redirects are followed by ``shared.http_redirects``: no 3xx body is read,
HTTPS may not be left, the answer must be uncompressed, and the archive may
not pass ``MAX_BYTES`` (#590).
"""

from __future__ import annotations

import hashlib
import logging
import math
from pathlib import Path
from typing import Optional, Union

import requests

from shared.http_redirects import open_download

logger = logging.getLogger(__name__)

# (connect, read) timeouts.  Read timeout is generous because CDNs
# legitimately pause between chunks for several seconds during large
# transfers; the budget timer / cancel-event pattern in the wizard
# version is unnecessary here because parts-check is a fire-and-forget
# daemon with no UI cancel button.
HTTP_TIMEOUT = (10, 120)

CHUNK_SIZE = 65_536

# Cap on the archive on disk; the largest pinned one is about 195 MB (#590).
MAX_BYTES = 1024 ** 3


class DownloadFailedError(Exception):
    """Raised on transport, TLS, or HTTP-status failure.

    ``retryable`` is False when asking again cannot help (an HTTP 4xx
    answer other than 408 and 429: the pinned file is gone) and True for
    connection, TLS, timeout, stream and HTTP 5xx errors, and for the
    temporary HTTP 408 and 429.  ``retry_after`` is the wait in seconds
    a 429 or 503 asked for with ``Retry-After`` (None when absent or not
    a plain number of seconds).
    """

    def __init__(self, message: str = "download failed", *,
                 retryable: bool = True,
                 retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after


def _retry_after_seconds(resp: object) -> Optional[float]:
    """Return the ``Retry-After`` seconds of a 429/503 answer, else None.

    An HTTP-date, a negative or a non-finite value is ignored (issue #525).
    """
    if getattr(resp, "status_code", None) not in (429, 503):
        return None
    try:
        seconds = float(resp.headers.get("Retry-After", ""))  # type: ignore[attr-defined]
    except (AttributeError, TypeError, ValueError):
        return None
    return seconds if math.isfinite(seconds) and seconds >= 0 else None


class ChecksumMismatchError(Exception):
    """Raised when the downloaded file's SHA-256 doesn't match.

    ``expected`` / ``actual`` carry the lowercase-hex digests when the
    raiser knows them (``verify_sha256`` always does); ``None`` otherwise.
    """

    def __init__(
        self, message: str = "sha256 mismatch", *,
        expected: Optional[str] = None, actual: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.expected = expected
        self.actual = actual


def _too_large(dest_path: Path) -> DownloadFailedError:
    try:
        dest_path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("Could not remove the partial download %s: %s", dest_path, exc)
    return DownloadFailedError(f"download larger than {MAX_BYTES} bytes", retryable=False)


def _write_capped(resp: requests.Response, dest_path: Path) -> None:
    """Write the body to ``dest_path``, refusing more than ``MAX_BYTES``."""
    declared = resp.headers.get("Content-Length", "")
    if declared.isdecimal() and int(declared) > MAX_BYTES:
        raise _too_large(dest_path)
    written = 0
    with open(dest_path, "wb") as fh:
        for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
            written += len(chunk)
            if written > MAX_BYTES:
                break
            fh.write(chunk)
    if written > MAX_BYTES:  # outside the block: the file is closed (Windows)
        raise _too_large(dest_path)


def stream_download(
    url: str, dest_file: Union[str, Path],
) -> None:
    """HTTPS GET ``url`` into ``dest_file``.

    Raises ``DownloadFailedError`` on any transport / TLS / HTTP-status
    failure, or for more than ``MAX_BYTES`` (not retryable; the partial
    file is removed); the caller logs the exception and maps to
    ``error="download_failed"``.
    """
    dest_path = Path(dest_file)
    try:
        with open_download(url, HTTP_TIMEOUT) as resp:
            _write_capped(resp, dest_path)
    except requests.RequestException as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        raise DownloadFailedError(
            f"transport error: {exc.__class__.__name__}",
            retryable=not (
                status is not None and 400 <= status < 500
                and status not in (408, 429)
            ),
            retry_after=_retry_after_seconds(
                getattr(exc, "response", None)),
        ) from exc
    except OSError as exc:
        raise DownloadFailedError(
            f"io error during download: {exc.__class__.__name__}",
        ) from exc


def compute_sha256(path: Union[str, Path]) -> str:
    """Return the lowercase-hex SHA-256 digest of ``path``."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_sha256(
    path: Union[str, Path], expected: str,
) -> None:
    """Raise ``ChecksumMismatchError`` if ``path`` doesn't match.

    Comparison is lowercase-hex on both sides.
    """
    actual = compute_sha256(path)
    if actual.lower() != expected.lower():
        logger.error(
            "verify_sha256: %s mismatch (expected=%s actual=%s)",
            path, expected, actual,
        )
        raise ChecksumMismatchError(
            "sha256 mismatch",
            expected=expected.lower(), actual=actual.lower(),
        )
