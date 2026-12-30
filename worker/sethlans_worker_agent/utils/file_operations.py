# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
A collection of utility functions for file system and networking tasks.

This module provides platform-aware helpers for downloading files, verifying
their integrity, and handling different types of archives (e.g., ZIP, Tar, DMG).
"""

import hashlib
import json
import logging
import os
import pathlib
import shutil
import platform
import subprocess
import tarfile
import time
import zipfile
from tqdm import tqdm

from shared.http_redirects import open_download
from shared.outside_env import outside_env

logger = logging.getLogger(__name__)

# Download safety net (#115). Same shape as #113 / #114 manager-side
# (manager/workers/services/{blender,ffmpeg}_download.py). The connect/
# read tuple covers per-chunk stalls. The wall-clock budget covers the
# adversarial case where a server drips a byte every few seconds —
# below the read timeout but cumulatively unbounded — so iter_content
# loops would never raise on their own.
HTTP_TIMEOUT = (10, 120)  # (connect, read) seconds
STALL_BUDGET_SECONDS = 30 * 60  # 30-minute hard ceiling per download


# --- JSON Operations ---
def load_json(file_handle):
    """
    Convenience wrapper for loading JSON data from a file handle.

    Args:
        file_handle (file): An open file handle for a JSON file.

    Returns:
        dict or list: The loaded JSON data.
    """
    return json.load(file_handle)


def dump_json(data, file_handle):
    """
    Convenience wrapper for dumping data to a JSON file handle with indentation.

    Args:
        data (dict or list): The data to serialize to JSON.
        file_handle (file): An open file handle for the destination file.
    """
    json.dump(data, file_handle, indent=4)


# --- Download and Archive Operations ---
def download_file(url, dest_folder, session=None):
    """
    Downloads a file from a URL to a local destination with a progress bar.

    Args:
        url (str): The URL of the file to download.
        dest_folder (str): The path to the local directory to save the file.
        session (requests.Session, optional): A requests session to use for
            the download. When downloading from the manager (self-signed TLS),
            pass the pinning session from ``tls_adapter.get_session()``.
            When None, uses a session of its own (fine for public URLs).
            Redirects are followed without reading their bodies, and a
            compressed answer is refused (``shared.http_redirects``).

    Returns:
        str: The full local path to the downloaded file.
    """
    local_filename = url.split('/')[-1]
    download_path = os.path.join(dest_folder, local_filename)

    logger.info(f"Downloading {url} to {download_path}...")
    deadline = time.monotonic() + STALL_BUDGET_SECONDS
    try:
        with open_download(url, HTTP_TIMEOUT, session) as r:
            total_size = int(r.headers.get('content-length', 0))
            with open(download_path, 'wb') as f, tqdm(
                    total=total_size, unit='iB', unit_scale=True, desc=local_filename
            ) as bar:
                for chunk in r.iter_content(chunk_size=8192):
                    if time.monotonic() > deadline:
                        raise TimeoutError(
                            f"Download exceeded {STALL_BUDGET_SECONDS}s "
                            f"wall-clock budget; aborting: {url}"
                        )
                    size = f.write(chunk)
                    bar.update(size)
    except Exception:
        # #115: a partial file from a hung / failed download is junk.
        # Cleanup is best-effort; swallow OSError so the original
        # exception still propagates to the caller. Excludes
        # KeyboardInterrupt / SystemExit (BaseException-only) so
        # process-shutdown signals follow their usual fast path.
        try:
            if os.path.exists(download_path):
                os.remove(download_path)
        except OSError as cleanup_exc:
            logger.warning(
                "Could not remove partial download %s: %s",
                download_path, cleanup_exc,
            )
        raise
    logger.info("Download complete.")
    return download_path


def verify_hash(file_path, expected_hash, algorithm='sha256'):
    """
    Verifies the hash of a downloaded file against an expected value.

    Args:
        file_path (str): The path to the file to verify.
        expected_hash (str): The known hash value to compare against.
        algorithm (str): The hashing algorithm to use (e.g., 'sha256').

    Returns:
        bool: True if the hashes match, False otherwise.
    """
    logger.info(f"Verifying hash of {file_path}...")
    hasher = hashlib.new(algorithm)
    with open(file_path, 'rb') as f:
        while chunk := f.read(8192):
            hasher.update(chunk)

    calculated_hash = hasher.hexdigest()
    if calculated_hash == expected_hash:
        logger.info("Hash verification SUCCESS!")
        return True
    else:
        logger.error(f"Hash verification FAILED. Expected {expected_hash}, got {calculated_hash}")
        return False


def handle_dmg_extraction_on_mac(dmg_path, extract_to):
    """
    Mounts a macOS `.dmg` file, copies the `.app` bundle, and unmounts it.

    This function uses `hdiutil` for mounting/unmounting and `shutil` for copying.
    It's a platform-specific solution for macOS.

    Args:
        dmg_path (str): The path to the downloaded `.dmg` file.
        extract_to (str): The destination directory for the extracted `.app`.

    Returns:
        str: The path to the directory containing the extracted application.

    Raises:
        subprocess.CalledProcessError: If `hdiutil` fails.
        IOError: If the `.app` bundle cannot be found in the mounted image.
    """
    logger.info(f"Mounting {dmg_path}...")
    mount_point = os.path.join("/Volumes", f"BlenderMount_{int(time.time())}")
    hdiutil_command = ["hdiutil", "attach", dmg_path, "-mountpoint", mount_point, "-nobrowse"]

    try:
        process = subprocess.run(hdiutil_command, check=True, capture_output=True, text=True, env=outside_env())
        logger.debug(f"hdiutil attach stdout:\n{process.stdout}")

        app_dir = next((d for d in os.listdir(mount_point) if d.endswith(".app")), None)
        if not app_dir:
            raise IOError("Could not find .app directory in the mounted DMG.")

        source_app_path = os.path.join(mount_point, app_dir)

        # 1. Define the standard installation directory name (e.g., blender-4.5.0-macos-arm64)
        install_dir_name = os.path.basename(dmg_path).replace(".dmg", "")
        # 2. Create the full path for that standard installation directory.
        install_dir_path = os.path.join(extract_to, install_dir_name)
        # 3. Define the final destination for the .app bundle *inside* the install directory.
        final_app_dest_path = os.path.join(install_dir_path, app_dir)

        if os.path.exists(install_dir_path):
            shutil.rmtree(install_dir_path)

        logger.info(f"Copying {source_app_path} to {final_app_dest_path}...")
        # 4. Copy the .app bundle to its correct final destination.
        shutil.copytree(source_app_path, final_app_dest_path)

        return install_dir_path

    except subprocess.CalledProcessError as e:
        logger.critical(f"hdiutil attach failed with exit code {e.returncode}.")
        logger.error(f"STDOUT from hdiutil:\n{e.stdout}")
        logger.error(f"STDERR from hdiutil:\n{e.stderr}")
        raise e

    finally:
        if os.path.exists(mount_point):
            logger.info(f"Unmounting {mount_point}...")
            subprocess.run(["hdiutil", "detach", mount_point, "-quiet"], check=False, env=outside_env())


def _win_long_path(path_str):
    """On Windows, return an extended-length path to bypass MAX_PATH."""
    if platform.system() == 'Windows':
        return f"\\\\?\\{path_str}"
    return path_str


def _safe_zip_extract(archive_path, extract_to):
    """
    Extracts a zip archive with path traversal protection.

    Every member path is resolved and verified to stay within the
    target extraction directory. Members with absolute paths or ``..``
    components that would escape the target are rejected.

    Args:
        archive_path (str): The full path to the zip archive.
        extract_to (str): The destination directory for extraction.

    Raises:
        ValueError: If any member path resolves outside the target.
    """
    target = pathlib.Path(extract_to).resolve()
    with zipfile.ZipFile(archive_path, 'r') as zf:
        for member in zf.namelist():
            member_path = (target / member).resolve()
            if not member_path.is_relative_to(target):
                raise ValueError(
                    f"Zip archive contains path traversal entry: {member}"
                )
        zf.extractall(path=_win_long_path(str(target)))


def extract_archive(archive_path, extract_to):
    """
    Extracts an archive to a specified directory, handling different formats.

    This function acts as a dispatcher, using a platform-specific handler for
    `.dmg` files on macOS, and the `tarfile` module with a secure filter for
    `.tar.xz` archives. Other formats are handled by `shutil.unpack_archive`.

    Args:
        archive_path (str): The full path to the archive file.
        extract_to (str): The destination directory for the extracted contents.

    Returns:
        str: The full path to the top-level directory of the extracted contents.
    """
    archive_name = os.path.basename(archive_path)

    if platform.system() == "Darwin" and archive_path.endswith(".dmg"):
        logger.info("macOS .dmg detected, using custom handler.")
        extracted_path = handle_dmg_extraction_on_mac(archive_path, extract_to)
        logger.info(f"DMG processing complete. Extracted to {extracted_path}.")
        return extracted_path

    elif archive_path.endswith(".tar.xz"):
        logger.info(f"Extracting {archive_path} to {extract_to} using tarfile with 'data' filter...")
        with tarfile.open(archive_path, 'r:xz') as tar:
            resolved = str(pathlib.Path(extract_to).resolve())
            tar.extractall(path=_win_long_path(resolved), filter='data')
        extracted_dir_name = archive_name[:-7]
    elif archive_path.endswith(".zip"):
        logger.info(f"Extracting {archive_path} to {extract_to} using zipfile...")
        _safe_zip_extract(archive_path, extract_to)
        extracted_dir_name = archive_name[:-4]
    else:
        logger.info(f"Extracting {archive_path} to {extract_to} using shutil...")
        shutil.unpack_archive(archive_path, extract_to)
        extracted_dir_name = archive_name

    full_extracted_path = os.path.join(extract_to, extracted_dir_name)
    logger.info(f"Extraction complete to {full_extracted_path}.")
    return full_extracted_path


def cleanup_archive(archive_path):
    """
    Deletes the specified file from the filesystem.

    Args:
        archive_path (str): The path to the file to delete.
    """
    logger.info(f"Cleaned up temporary download file: {archive_path}")
    os.remove(archive_path)
