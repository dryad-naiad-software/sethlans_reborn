# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Is the data folder that setup made still there? (#928), stdlib only.

Setup creates the data folder, with its marker, before it marks
``sethlans.ini`` finished. So once setup is finished a missing or empty
folder is never a first start: its drive is not connected, or ``data_dir``
names another place. :func:`require_present` then raises
:class:`DataFolderMissingError` and nothing is created; a new, empty folder
would look like a Sethlans with no accounts and no projects.

A folder without the marker counts as present when its ``manager/`` or
``worker/`` holds anything (data older than the marker, or a marker that a
copy left out). Other files do not: another drive, or the folder a drive is
mounted on, can hold some.

:func:`deciding_data_root` is the one rule for when ``[paths] data_dir``
decides at all. With an operator's override (Docker's ``/data``), without a
``data_dir`` (the default folder) or before setup is finished nothing is
checked here.
"""
import os
from pathlib import Path
from typing import Optional

from shared import frozen_paths, settings_file
from shared.data_folder_rules import COMPONENTS, MARKER_NAME, DataFolderError, is_link


class DataFolderMissingError(DataFolderError):
    """Setup is finished, but its data folder is missing or holds no Sethlans data."""


def deciding_data_root(component: str) -> Optional[Path]:
    """``[paths] data_dir`` when it decides where ``component``'s data goes, else ``None``.

    ``SETHLANS_DATA_ROOT`` and ``SETHLANS_{COMPONENT}_DATA_DIR`` override it. Raises
    ``ValueError`` for a relative path.
    """
    if frozen_paths.env_path(f"SETHLANS_{component.upper()}_DATA_DIR") is not None:
        return None
    if frozen_paths.env_path(frozen_paths.DATA_ROOT_ENV) is not None:
        return None
    return settings_file.configured_data_root()


def _holds_anything(folder: Path) -> bool:
    try:
        with os.scandir(folder) as entries:
            return next(entries, None) is not None
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True  # there, but not readable: whoever uses it next says why


def _missing(root: Path) -> Optional[str]:
    """What is wrong with ``root``, or ``None``; a link or a file is left to the folder's own checks."""
    if not os.path.lexists(root):
        return f"The data folder {root} cannot be found."
    if is_link(root) or not root.is_dir() or os.path.lexists(root / MARKER_NAME):
        return None
    if not any(_holds_anything(root / name) for name in COMPONENTS):
        return f"The data folder {root} holds no Sethlans data."
    return None


def require_present(component: str) -> None:
    """Raise :class:`DataFolderMissingError` when setup is finished and its data folder is gone."""
    root = deciding_data_root(component)
    if root is None or settings_file.setup_finished() is None:
        return
    problem = _missing(root)
    if problem is not None:
        raise DataFolderMissingError(
            f"{problem} Connect the drive it is on, or correct data_dir in {settings_file.settings_path()}, "
            "then start Sethlans again. Nothing was created or changed.")
