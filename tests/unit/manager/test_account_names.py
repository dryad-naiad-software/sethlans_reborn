# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-AC-4 (usernames) and UR-AC-5 (the one password rule), without a database."""
import pytest

from sethlans_manager.admin_fields import clean_username
from sethlans_manager.password_rules import password_problems
from sethlans_manager.setup_mode import fields
from sethlans_manager.setup_mode.validate_admin import check_password
from workers.account_names import new_username_problems, username_key


@pytest.mark.parametrize('name', ['abc', 'Ann', 'a.b-c_d', 'a' * 32, 'x1y2z3'])
def test_good_names(name):
    """UR-AC-4: 3 to 32 ASCII letters, digits, dot, underscore and hyphen."""
    assert new_username_problems(name) == []


@pytest.mark.parametrize('name', [
    pytest.param('ab', id='too-short'),
    pytest.param('a' * 33, id='too-long'),
    pytest.param('ann\n', id='trailing-newline'),
    pytest.param(' ann', id='space'),
    pytest.param('a b c', id='inner-space'),
    pytest.param('ann@home', id='at-sign'),
    pytest.param('\u0430nn', id='cyrillic-a'),
    pytest.param('\uff41\uff4e\uff4e', id='fullwidth-letters'),
    pytest.param('\u212aelvin', id='kelvin-sign'),
    pytest.param('\u0131ann', id='dotless-i'),
    pytest.param('', id='empty'),
    pytest.param(None, id='not-text'),
])
def test_bad_names(name):
    """UR-AC-4: ASCII only, by fullmatch; lookalike letters and a trailing newline are refused."""
    assert new_username_problems(name)


@pytest.mark.parametrize('name', ['worker_box', 'Worker_box', 'WORKER_X', 'worker_'])
def test_the_worker_prefix_is_refused_in_any_case(name):
    """UR-AC-4: the prefix worker_ belongs to worker agents."""
    assert new_username_problems(name) == ["A username cannot start with worker_."]


def test_case_variants_share_one_key():
    """UR-AC-4: the key decides uniqueness, so Ann and ann (and ANN) are one name."""
    assert username_key('Ann') == username_key('ann') == username_key('ANN') == 'ann'


@pytest.mark.parametrize('password, username', [('annannannann', 'annannannann'), ('a-fine-passphrase-77', 'ann')])
def test_setup_page_and_accounts_use_one_password_rule(password, username):
    """UR-AC-5: setup's check_password reports exactly what password_problems says."""
    errors = fields.Errors()
    ok = check_password(password, username, '', 'admin.password', errors)
    assert errors.by_field.get('admin.password', []) == password_problems(password, username, '')
    assert ok is (not password_problems(password, username, ''))


@pytest.mark.parametrize('name', ['worker_x', 'Worker_x', 'WORKER_X'])
def test_setup_and_the_environment_refuse_a_new_first_admin_named_worker(name):
    """UR-AC-4: a new first admin cannot take the worker agents' prefix, in any case (setup and SETHLANS_ADMIN_*)."""
    assert clean_username(name)[1]
    assert clean_username('workers')[1] == []
