# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""#870: a person chooses how their own new projects start, guided or advanced."""
import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from drf_spectacular.generators import SchemaGenerator

from workers.models import Account

from .helpers import USER_URL, browser, make_user, sign_in

pytestmark = pytest.mark.django_db
URL = '/api/auth/new-project-mode/'
ADVANCED = {'new_project_mode': 'advanced'}


def _mode(user):
    return Account.objects.get(user=user).new_project_mode


@pytest.mark.parametrize('staff', [False, True], ids=['user', 'admin'])
def test_it_starts_guided_and_changes_for_the_caller_only(staff):
    """#870: guided at first; the choice holds for the account, also after signing in again, and for nobody else."""
    ann, bob = make_user('ann', staff=staff), make_user('bob')
    client = sign_in(ann)
    assert client.get(USER_URL).json()['new_project_mode'] == 'guided'
    answer = client.put(URL, ADVANCED, format='json')
    assert (answer.status_code, answer.json()) == (200, ADVANCED)
    assert client.get(USER_URL).json()['new_project_mode'] == 'advanced'
    assert sign_in(ann).get(USER_URL).json()['new_project_mode'] == 'advanced'
    assert _mode(bob) == 'guided'


@pytest.mark.parametrize('body', [
    {}, None, [], {'new_project_mode': 'expert'}, {'new_project_mode': None}, {'new_project_mode': ['advanced']},
    {**ADVANCED, 'may_send_unreal': True}, {**ADVANCED, 'username': 'bob'},
], ids=str)
def test_any_other_body_is_refused(body):
    """#870: 400 and nothing is stored, also when only one key too many is sent."""
    user = make_user('ann')
    assert sign_in(user).put(URL, body, format='json').status_code == 400
    assert _mode(user) == 'guided'


def test_it_needs_a_session_json_and_csrf():
    """#870: 401 without a session, 415 for form data, 403 without the CSRF token."""
    user = make_user('ann')
    assert browser().put(URL, ADVANCED, format='json').status_code == 401
    client = sign_in(user)
    assert client.put(URL, ADVANCED).status_code == 415
    client.credentials()  # drop the CSRF header
    assert client.put(URL, ADVANCED, format='json').status_code == 403
    assert _mode(user) == 'guided'


def test_a_due_password_change_comes_first():
    """#870: refused like every other route, though ``auth/user/`` still answers."""
    user = make_user('ann', must_change=True)
    answer = sign_in(user).put(URL, ADVANCED, format='json')
    assert (answer.status_code, answer.json()['code']) == (403, 'password_change_required')
    assert _mode(user) == 'guided'


def test_only_its_column_is_written():
    """#870: a tick or reset an admin stores at the same moment is never written back."""
    client = sign_in(make_user('ann'))
    with CaptureQueriesContext(connection) as queries:
        client.put(URL, ADVANCED, format='json')
    writes = [query['sql'] for query in queries if query['sql'].startswith(('UPDATE', 'INSERT'))]
    assert len(writes) == 1
    assert writes[0].split(' SET ')[1].split(' WHERE ')[0].count('=') == 1 and 'new_project_mode' in writes[0]


def test_an_admin_without_an_account_row_gets_one():
    """#870: the choice is kept also when the row is missing."""
    boss = make_user('boss', staff=True)
    client = sign_in(boss)
    Account.objects.filter(user=boss).delete()
    assert client.put(URL, ADVANCED, format='json').status_code == 200
    assert _mode(boss) == 'advanced'


def test_an_admin_neither_sees_nor_sets_it_for_others():
    """#870: it is not in the list of accounts, and the change of an account refuses it."""
    ann, client = make_user('ann'), sign_in(make_user('boss', staff=True))
    assert 'new_project_mode' not in client.get('/api/users/').content.decode()
    assert client.patch(f'/api/users/{ann.pk}/', ADVANCED, format='json').status_code == 400
    assert _mode(ann) == 'guided'


def test_the_schema():
    """#870: the values and their meaning are in the API description, for reading and for changing."""
    parts = SchemaGenerator().get_schema(request=None, public=True)
    assert parts['components']['schemas']['NewProjectModeEnum']['enum'] == ['guided', 'advanced']
    for name in ('SessionUserResponse', 'NewProjectModeBody'):
        assert parts['components']['schemas'][name]['properties']['new_project_mode']['description']
    assert set(parts['paths']['/api/auth/new-project-mode/']) == {'put'}
    assert set(parts['paths']['/api/auth/new-project-mode/']['put']['responses']) == {'200', '400', '401', '403'}
