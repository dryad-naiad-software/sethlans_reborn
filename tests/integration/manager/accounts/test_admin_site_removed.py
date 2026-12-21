# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-AC-6: Django's admin site is gone; ``run_manager --manage changepassword`` is the way back in."""
import importlib

import pytest
from django.conf import settings
from django.urls import resolve

from sethlans_manager import manage_dispatch

from .helpers import make_user


def test_admin_site_is_gone():
    """UR-AC-6: /admin/ only reaches the web app's catch-all; the admin and messages apps and workers.admin are gone."""
    for path in ('/admin/', '/admin/login/', '/admin/workers/asset/'):
        assert resolve(path).url_name == 'web-app'
    assert not {'django.contrib.admin', 'django.contrib.messages'} & set(settings.INSTALLED_APPS)
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module('workers.admin')


@pytest.mark.django_db
def test_changepassword_runs_through_the_manage_dispatch(mocker):
    """UR-AC-6: the dispatcher allows ``changepassword``; the password is read with getpass, not argv."""
    user = make_user('boss', staff=True)
    mocker.patch.object(manage_dispatch, 'setup_django_for_management')
    mocker.patch('getpass.getpass', return_value='a-new-passphrase-2026')

    with pytest.raises(SystemExit) as stop:
        manage_dispatch.dispatch_manage_mode(['run_manager.py', '--manage', 'changepassword', 'boss'])

    assert stop.value.code == 0
    user.refresh_from_db()
    assert user.check_password('a-new-passphrase-2026')
