# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""``tests._tmp_folders``: which ``tmp_path`` folders a run keeps, in a small pytest run of its own."""
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

INNER_TESTS = '''
import os
import stat

import pytest

held = []


@pytest.fixture
def broken_setup(tmp_path):
    raise RuntimeError('setup')


@pytest.fixture
def broken_teardown(tmp_path):
    yield
    raise RuntimeError('teardown')


def test_passes(tmp_path):
    (tmp_path / 'sub').mkdir()
    (tmp_path / 'sub' / 'file').write_text('x')


def test_works_inside(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)


def test_body_fails(tmp_path):
    (tmp_path / 'trace').write_text('x')
    assert False


def test_setup_fails(broken_setup):
    pass


def test_teardown_fails(broken_teardown):
    pass


def test_locked_and_read_only(tmp_path):
    held.append(open(tmp_path / 'open', 'w'))
    (tmp_path / 'fixed').write_text('x')
    (tmp_path / 'fixed').chmod(stat.S_IREAD)


def test_linked(tmp_path, tmp_path_factory):
    outside = tmp_path_factory.mktemp('outside')
    (outside / 'kept').write_text('x')
    if os.name == 'nt':
        import _winapi
        _winapi.CreateJunction(str(outside), str(tmp_path / 'link'))
    else:
        (tmp_path / 'link').symlink_to(outside)
'''


def test_only_the_folders_of_failed_tests_stay(tmp_path):
    """A failure in setup, body or teardown keeps the folder; what cannot be removed is no warning; no link is followed."""
    inner, base = tmp_path / 'inner', tmp_path / 'base'
    inner.mkdir()
    (inner / 'pytest.ini').write_text('[pytest]\n', encoding='utf-8')
    (inner / 'test_inner.py').write_text(INNER_TESTS, encoding='utf-8')
    env = {**os.environ, 'PYTHONPATH': str(ROOT), 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1'}
    env.pop('PYTEST_ADDOPTS', None)

    run = subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-W', 'error', '-p', 'tests._tmp_folders', '-p', 'no:cacheprovider',
         f'--basetemp={base}', 'test_inner.py'],
        cwd=inner, env=env, capture_output=True, text=True, timeout=60)

    summary = run.stdout.strip().splitlines()[-1]
    assert summary.startswith('1 failed, 5 passed, 2 errors'), run.stdout + run.stderr
    assert 'warning' not in summary
    left = {path.name for path in base.iterdir() if path.is_dir()}
    assert {'test_body_fails0', 'test_setup_fails0', 'test_teardown_fails0', 'outside0'} <= left
    assert not left & {'test_passes0', 'test_works_inside0', 'test_linked0'}
    assert (base / 'test_body_fails0' / 'trace').exists() and (base / 'outside0' / 'kept').exists()
