# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The ``tmp_path`` folder of a passed test goes as soon as the test is over.

pytest gives each ``tmp_path`` a number by listing every folder of the run,
so a run that keeps them all gets slower with every test. Its own setting
``tmp_path_retention_policy = failed`` also removes the folder of a test
whose setup or teardown failed, and it removes before the fixtures made
ahead of ``tmp_path`` have ended. Here a folder stays when any part of its
test failed, and goes only after the whole teardown.

Folders from ``tmp_path_factory`` are left alone. pytest still removes the
rest of a run three runs later.

A later test may get the path of an earlier, removed folder again: state
kept per path must not outlive its test.
"""
import shutil

import pytest

_FAILED = pytest.StashKey[bool]()


@pytest.hookimpl(wrapper=True, tryfirst=True)  # outermost, so the reports are final (a strict xfail that passed failed)
def pytest_runtest_makereport(item):
    report = yield
    if report.failed:
        item.stash[_FAILED] = True
    elif report.when == 'teardown' and not item.stash.get(_FAILED, False):
        folder = (getattr(item, 'funcargs', None) or {}).get('tmp_path')
        if folder is not None:
            # A file that is still open or read-only stays behind without a warning; a link goes, never its target.
            shutil.rmtree(folder, ignore_errors=True)
    return report
