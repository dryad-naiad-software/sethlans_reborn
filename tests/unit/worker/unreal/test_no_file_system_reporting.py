# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
A test that fails while ``block_file_system`` is on is still reported by name (#390, #408).

Replacing the real ``os.stat`` broke pytest's own failure report
(``inspect`` and ``linecache`` stat the test's source file): a full run
ended in an internal error and its summary named no failing test.
``block_file_system`` now replaces only the module's own ``os`` and ``open``.
"""
import pytest

from tests.unit.worker.unreal import _no_file_system  # noqa: F401 (imported before the inner run, so it stays loaded)

pytest_plugins = ('pytester',)

FAILING_TEST = '''
import os
import types

from tests.unit.worker.unreal._no_file_system import block_file_system


def test_fails_while_blocked(monkeypatch):
    module = types.ModuleType('under_test')
    module.os = os
    block_file_system(monkeypatch, module)
    assert 'reported' == 'hidden'
'''


def test_failure_under_the_block_is_reported_by_name(pytester, monkeypatch):
    """#390 (#408): a failing assertion under ``block_file_system`` gives one failure named in the
    summary and no pytest internal error."""
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')  # only pytest's own plugins in the inner run
    pytester.makepyfile(test_blocked=FAILING_TEST)

    result = pytester.runpytest_inprocess('-p', 'no:cacheprovider', '-rf')

    output = result.stdout.str()
    assert result.ret == pytest.ExitCode.TESTS_FAILED, output
    assert 'INTERNALERROR' not in output
    result.stdout.fnmatch_lines(['FAILED test_blocked.py::test_fails_while_blocked - AssertionError*'])
