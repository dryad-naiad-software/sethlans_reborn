# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Blender version synchronization between worker and manager.

Handles:
- Parsing required_blender_versions from heartbeat responses.
- Comparing required versions against locally installed versions.
- Downloading missing versions and upgrading patches.
- Cleaning up versions no longer required by the manager, and older patches
  of a required series once its required patch is installed (#780).
- Cleaning up only with no job, and deferring downloads while the worker is busy
  rendering (``version_drain`` makes room for them when no idle moment comes by
  itself, #777).

Thread safety: installs go through ``blender_wait.attempt``, which skips a
version in back-off or waiting for the manager and otherwise calls
``blender_install.install`` without blocking (BS-WK-3, BS-WK-9, BS-WK-10).
Cleanup uses ToolManager.
"""

import logging
import threading
from typing import Dict, List, Set

from shared.blender_sources import is_version, version_key
from shared.blender_sources.platforms import series_of
from sethlans_worker_agent import blender_wait
from sethlans_worker_agent.tool_manager import tool_manager_instance

logger = logging.getLogger(__name__)

# Queued version downloads for when the worker is busy (P2-F6).
_pending_downloads: List[Dict[str, str]] = []
_pending_lock = threading.Lock()

_not_removed: Set[str] = set()  # failed removals, left until required again or a restart (main loop thread only)


def parse_required_versions(heartbeat_response):
    """Extract the required_blender_versions list from a heartbeat response."""
    if not heartbeat_response:
        return []
    versions = heartbeat_response.get('required_blender_versions', [])
    if not isinstance(versions, list):
        logger.warning("Unexpected required_blender_versions format in heartbeat.")
        return []
    return versions


def get_installed_versions():
    """Return a dict mapping series -> full version for installed Blenders."""
    installed = {}
    for b in tool_manager_instance.scan_for_local_blenders():
        version = b['version']
        series = '.'.join(version.split('.')[:2])
        # Keep the highest patch per series if multiple are installed.
        if series not in installed or version_key(version) > version_key(installed[series]):
            installed[series] = version
    return installed


def compute_download_actions(required_versions, installed_versions):
    """Determine which versions need downloading or upgrading."""
    actions = []
    for req in required_versions:
        series = req.get('series', '')
        required_ver = req.get('version', '')
        if not series or not required_ver:
            continue
        installed_ver = installed_versions.get(series)
        if not installed_ver:
            # Missing entirely -- need to download (P2-F2).
            actions.append(req)
        elif version_key(required_ver) > version_key(installed_ver):
            # Newer patch available -- upgrade (P4-F2).
            actions.append(req)
    return actions


def compute_removable_versions(required_versions, installed_versions):
    """Installed versions whose series is no longer required (P5-F6)."""
    required_series = {r.get('series', '') for r in required_versions}
    return [version for series, version in installed_versions.items() if series not in required_series]


def compute_superseded_versions(required_versions):
    """Installed patches older than the required, installed and usable patch of their series (#780).

    Read from disk, so it also finds what a queued or an earlier upgrade left. A required version is never listed.
    """
    wanted = {r.get('version') for r in required_versions}
    usable = {series_of(version): version for version in wanted
              if is_version(version) and tool_manager_instance.get_blender_executable_path(version)}
    superseded = set()
    for blender in tool_manager_instance.scan_for_local_blenders():
        version = blender['version']
        newer = usable.get(series_of(version)) if is_version(version) else None
        if newer and version not in wanted and version_key(version) < version_key(newer):
            superseded.add(version)
    return sorted(superseded, key=version_key)


def download_versions(actions):
    """Download a list of required Blender versions. Returns success count."""
    success_count = 0
    for action in actions:
        version = action.get('version', '')
        if not version:
            continue
        skipped = blender_wait.skip_reason(version)
        if skipped:
            logger.info(f"Skipping Blender {version} -- {skipped}.")
            continue
        logger.info(f"Downloading required Blender version {version}...")
        if blender_wait.attempt(version):
            success_count += 1
            logger.info(f"Successfully installed Blender {version}.")
    return success_count


def upgrade_patch_versions(actions, installed_versions):
    """Download new patches and remove old ones for upgraded series (P4-F2, P4-F4)."""
    success_count = 0
    for action in actions:
        series = action.get('series', '')
        new_version = action.get('version', '')
        old_version = installed_versions.get(series)

        if not old_version or not new_version:
            continue
        if version_key(new_version) <= version_key(old_version):
            continue
        skipped = blender_wait.skip_reason(new_version)
        if skipped:
            logger.info(f"Skipping upgrade to {new_version} -- {skipped}.")
            continue
        blender_wait.clear_failure(old_version)
        logger.info(f"Upgrading {series}: {old_version} -> {new_version}")
        if blender_wait.attempt(new_version):
            tool_manager_instance.remove_blender_version(old_version)
            success_count += 1
    return success_count


def remove_unrequired_versions(removable_versions):
    """Remove versions not in the manager's required list (P5-F6)."""
    for version in removable_versions:
        if version in _not_removed or tool_manager_instance.is_version_in_use(version):
            continue  # one in use goes at a later sync
        logger.info(f"Removing unrequired Blender version {version}.")
        if not tool_manager_instance.remove_blender_version(version):
            _not_removed.add(version)


def queue_pending_downloads(actions):
    """Queue downloads for when the worker finishes its current job (P2-F6)."""
    with _pending_lock:
        _pending_downloads.clear()
        _pending_downloads.extend(actions)
    if actions:
        logger.info(f"Queued {len(actions)} version download(s) for after current job.")


def pending_versions():
    """The versions queued while jobs run (``version_drain``, #777)."""
    with _pending_lock:
        return [action['version'] for action in _pending_downloads]


def process_pending_downloads():
    """Process any queued downloads. Call when the worker becomes idle."""
    with _pending_lock:
        actions = list(_pending_downloads)
        _pending_downloads.clear()
    if actions:
        logger.info(f"Processing {len(actions)} queued version download(s).")
        download_versions(actions)


def sync_versions(heartbeat_response, is_busy):
    """
    Sync installed versions against manager requirements on heartbeat.

    Returns True if at least one required version is installed.
    """
    required = parse_required_versions(heartbeat_response)
    if not required:
        logger.debug("No required_blender_versions in heartbeat response.")
        return True

    _not_removed.difference_update(r.get('version') for r in required)
    installed = get_installed_versions()
    actions = compute_download_actions(required, installed)
    blender_wait.keep_waits(a['version'] for a in actions)  # a version no longer to download waits no more

    # Separate new installs from patch upgrades.
    new_installs = [a for a in actions if a['series'] not in installed]
    upgrades = [a for a in actions if a['series'] in installed]

    # The queue holds what is missing now: a version no longer required leaves it, and an idle worker installs here.
    queue_pending_downloads(actions if is_busy else [])
    if not is_busy:
        if new_installs:
            download_versions(new_installs)
        if upgrades:
            # Re-read installed after new downloads.
            installed = get_installed_versions()
            upgrade_patch_versions(upgrades, installed)

    # Cleanup, worked out anew by every idle sync (P5-F6, #780, #781): a running or claimed job keeps every version.
    if not is_busy:
        remove_unrequired_versions(compute_removable_versions(required, get_installed_versions()))
        remove_unrequired_versions(compute_superseded_versions(required))

    # Check if at least one required version is installed.
    installed = get_installed_versions()
    required_series = {r.get('series', '') for r in required}
    return any(s in installed for s in required_series)
