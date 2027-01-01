# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The manager start's data-folder check (FR-DF-2), before anything imports
the settings.

``logging_config`` prepares a data folder chosen in setup
(``[paths] data_dir``) when the settings are imported, so an unusable one
would stop the start with a traceback from deep inside Django's set-up.
``run_manager`` calls :func:`require_usable_data_folder` first instead:
one clear line on stderr and exit 13. The later call in ``logging_config``
then finds the folder ready (the check is idempotent).

A settings file that exists but cannot be used ends the same way, because
it would name the data folder; so does a data folder that is gone after
setup (#928). Nothing is created then.

Exit 13 is "data folder or settings file unusable", next to 10 (setup saved), 11 (first
start failed) and 12 (no admin account); all in
``shared.manager_exit_codes``.
"""
import sys

from shared import settings_file
from shared.data_folder import DataFolderError, ensure_configured_data_root
from shared.data_folder_presence import DataFolderMissingError
from shared.manager_exit_codes import EXIT_DATA_FOLDER
from shared.start_failure import DATA_FOLDER, report


def require_usable_data_folder() -> None:
    """Prepare the configured data folder, or print why not and exit 13."""
    problem = settings_file.setup_status()[1]
    if problem is not None:
        report(problem)
        sys.exit(EXIT_DATA_FOLDER)
    try:
        ensure_configured_data_root("manager")
    except DataFolderMissingError as exc:
        report(str(exc), DATA_FOLDER)  # not "choose another": the data is somewhere else
        sys.exit(EXIT_DATA_FOLDER)
    except (DataFolderError, ValueError) as exc:
        reason = str(exc).rstrip(".")
        report(f"The data folder cannot be used: {reason}. Run Reset setup to choose another.")
        sys.exit(EXIT_DATA_FOLDER)
