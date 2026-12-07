# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

"""
Clean-up for a failed ``setup_class`` in the E2E harnesses (#457).

pytest does not call ``teardown_class`` when ``setup_class`` raises, so a
failure after the temp folder is made or a process is started would leave
both behind. ``run_guarded_setup`` runs the boot steps and, on any
exception, runs the class's own ``teardown_class`` and re-raises the
original exception. A clean-up failure is logged, never raised over it.
"""

import logging

logger = logging.getLogger(__name__)


def run_guarded_setup(cls, boot):
    """Run ``boot()``; on any exception clean up with ``cls.teardown_class``.

    ``teardown_class`` must cope with a partly started state.
    """
    try:
        boot()
    except BaseException:
        try:
            cls.teardown_class()
        except Exception:
            logger.exception("E2E setup clean-up failed; original error follows")
        raise
