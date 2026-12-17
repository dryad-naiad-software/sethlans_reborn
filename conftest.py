# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Root conftest for the Sethlans Reborn test suite.

SETHLANS_SECURITY_DEBUG=True is set via pytest.ini [env] section
(pytest-env) so the insecure default SECRET_KEY is allowed.

Provides shared fixtures for authenticated API testing.
"""

import os
import shutil
import tempfile

import pytest

_SETTINGS_DIR_VAR = "SETHLANS_SETTINGS_DIR"

# #532: ``sethlans_worker_agent.config`` reads the worker's ``config.json``
# from the per-user identity folder when it is imported, so a test run read
# the real one of whoever ran it. A fixed path in ``pytest.ini`` would be
# shared by every run and keep files between runs, so each run gets its own
# folder, removed at the end. It is set here, at module level, not in
# ``pytest_configure``: pytest imports the initial conftests on the
# argument's path (many import worker modules that reach the config) in
# ``pytest_load_initial_conftests``, before ``pytest_configure``, and loads
# this root conftest before every deeper one. Tests that need another folder
# set ``SETHLANS_SETTINGS_DIR`` themselves; child processes build their own
# environment.
_scratch_settings_dir = tempfile.mkdtemp(prefix="sethlans-pytest-settings-")
os.environ[_SETTINGS_DIR_VAR] = _scratch_settings_dir


def pytest_unconfigure(config):
    """Remove this run's scratch settings folder (#532).

    A leftover folder (a file still held open on Windows, or the folder
    already gone) is harmless and never fails the run.
    """
    global _scratch_settings_dir
    if _scratch_settings_dir is not None:
        shutil.rmtree(_scratch_settings_dir, ignore_errors=True)
        _scratch_settings_dir = None


@pytest.fixture
def admin_user(db):
    """Create and return a staff/superuser for admin-level API tests."""
    from django.contrib.auth import get_user_model
    User = get_user_model()
    user = User.objects.create_superuser(
        username='admin', password='testpass123', email='admin@test.com',
    )
    return user


@pytest.fixture
def admin_client(admin_user):
    """Return an APIClient authenticated as an admin user."""
    from rest_framework.test import APIClient
    client = APIClient()
    client.force_authenticate(user=admin_user)
    return client


@pytest.fixture
def worker_user(db):
    """Create a worker-linked Django User with an auth token."""
    from django.contrib.auth import get_user_model
    from rest_framework.authtoken.models import Token
    from workers.models import Worker

    User = get_user_model()
    user = User.objects.create_user(
        username='worker_testhost', password='!unusable',
    )
    user.set_unusable_password()
    user.save()
    worker = Worker.objects.create(
        hostname='testhost', user=user, is_active=True,
    )
    token = Token.objects.create(user=user)
    return user, worker, token


@pytest.fixture
def worker_client(worker_user):
    """Return an APIClient authenticated as a worker via token."""
    from rest_framework.test import APIClient
    user, worker, token = worker_user
    client = APIClient()
    client.credentials(HTTP_AUTHORIZATION=f'Token {token.key}')
    return client
