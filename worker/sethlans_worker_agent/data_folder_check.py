# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker start's data-folder check (#928), before the agent is imported.

With the data folder from setup gone (a drive that is not connected, a
wrong ``data_dir``) the worker would make a new one and fetch everything
into it again. It ends with exit 13 and one plain sentence instead, the
code the manager uses for the same; the launcher starts it again only once
the folder is there.

Started by the launcher, it ends the same way when ``sethlans.ini`` exists
but cannot be used, because that file would name the data folder. A worker
run by hand goes on with the default folder, as before: from source the
file can belong to another account's manager.
"""
import os
import sys

from shared import settings_file

from shared.data_folder_presence import DataFolderMissingError, require_present
from shared.manager_exit_codes import EXIT_DATA_FOLDER

from sethlans_worker_agent.start_failure import DATA_FOLDER, REASON_FILE_ENV, report


def require_data_folder() -> None:
    """Return when the worker's data folder can be used or made; else say why not and exit 13."""
    problem = settings_file.setup_status()[1] if os.environ.get(REASON_FILE_ENV) else None
    if problem is not None:
        report(problem)
        sys.exit(EXIT_DATA_FOLDER)
    try:
        require_present("worker")
    except DataFolderMissingError as exc:
        report(str(exc), DATA_FOLDER)
        sys.exit(EXIT_DATA_FOLDER)
