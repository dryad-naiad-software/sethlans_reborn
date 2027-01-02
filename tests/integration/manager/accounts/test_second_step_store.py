# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the second step keeps in the database: codes that work once, and turning it off."""
import pytest
from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from workers.models import Account, BackupCode, ClientPairingCode, ClientToken, KnownComputer, SecondStep
from workers.services import client_pairing, login_limits
from workers.services.second_step import backup_codes, session_mark, state, totp

from .helpers import client_token_client, make_user
from .second_step_helpers import remember_computer, turn_on

pytestmark = pytest.mark.django_db
NOW_STEP = 60_000_000


@pytest.fixture
def ann():
    return make_user('ann')


def mark_in_database(user):
    return Account.objects.get(user_id=user.pk).session_mark


def plain(shown):
    return totp.read_typed(shown).code


@pytest.mark.parametrize('stored, step, accepted', [
    pytest.param(NOW_STEP - 1, NOW_STEP, True, id='newer'),
    pytest.param(NOW_STEP, NOW_STEP, False, id='same-code-again'),
    pytest.param(NOW_STEP + 1, NOW_STEP, False, id='older-than-the-last-one'),
    pytest.param(NOW_STEP + 2, NOW_STEP, True, id='clock-was-set-back'),
])
def test_a_phone_code_works_once(ann, stored, step, accepted):
    """A code seen over somebody's shoulder is worth nothing; a clock set back does not lock the owner out."""
    turn_on(ann, last_used_step=stored)
    row = SecondStep.objects.get(user=ann)

    assert totp.use_up_step(row, step, NOW_STEP) is accepted

    row.refresh_from_db()
    assert row.last_used_step == (step if accepted else stored)


def test_a_paper_code_works_once_and_only_for_its_user(ann):
    """Each code signs in one time; the used one stays, so the number left can be told."""
    ben = make_user('ben')
    shown = turn_on(ann)
    turn_on(ben)
    code = plain(shown[0])

    assert not backup_codes.use_up(ben.pk, code, timezone.now())
    assert backup_codes.use_up(ann.pk, code, timezone.now())
    assert not backup_codes.use_up(ann.pk, code, timezone.now())
    assert (backup_codes.count_left(ann.pk), backup_codes.count_left(ben.pk)) == (9, 10)


def test_a_new_set_of_paper_codes_replaces_the_old_one_whole(ann):
    """Ten new codes in the shown form; the old ones no longer work, and none is stored in clear or unbound."""
    old = turn_on(ann)
    backup_codes.use_up(ann.pk, plain(old[0]), timezone.now())

    new = backup_codes.replace_set(ann.pk)

    assert len(set(new)) == 10 and all(len(code) == 14 and code[4] == code[9] == '-' for code in new)
    assert not backup_codes.use_up(ann.pk, plain(old[1]), timezone.now())
    assert backup_codes.count_left(ann.pk) == 10
    code = plain(new[0])
    assert backup_codes.hash_code(ann.pk, code) != backup_codes.hash_code(ann.pk + 1, code)
    assert BackupCode.objects.filter(user=ann, code_hash=backup_codes.hash_code(ann.pk, code)).exists()


def test_turning_off_removes_what_belongs_to_it_and_ends_the_sessions(ann):
    """Codes, remembered computers and unused pairing codes go, the mark changes; editors and other people stay."""
    ben = make_user('ben')
    for token_hash, user in (('a' * 64, ann), ('b' * 64, ben)):
        client_token_client(user, 'blender')
        turn_on(user)
        remember_computer(user, token_hash)
        client_pairing.create_code(user, 'blender')
    marks = mark_in_database(ann), mark_in_database(ben)

    assert state.clear(ann.pk) is True

    for model in (SecondStep, BackupCode, KnownComputer, ClientPairingCode):
        assert set(model.objects.values_list('user_id', flat=True)) == {ben.pk}, model
    assert set(ClientToken.objects.values_list('user_id', flat=True)) == {ann.pk, ben.pk}
    assert mark_in_database(ann) not in ('', marks[0])
    assert mark_in_database(ben) == marks[1]


def test_turning_off_what_is_off_changes_nothing(ann):
    """No session ends and no pairing code goes when the second step was off already."""
    client_pairing.create_code(ann, 'blender')
    assert state.clear(ann.pk) is False
    assert mark_in_database(ann) == ''
    assert ClientPairingCode.objects.filter(user=ann).exists()


def test_a_person_without_an_account_row_gets_one_with_the_mark():
    """Somebody made on the command line has no row; without one their sessions would not end."""
    user = make_user('boss', staff=True, account=False)
    mark = session_mark.renew(user.pk)
    assert session_mark.mark_of(get_user_model().objects.get(pk=user.pk)) == mark


@pytest.mark.django_db(transaction=True)
def test_the_phone_code_counts_are_forgotten_only_after_the_commit(ann):
    """Turning off frees a blocked account at once; one that was rolled back leaves the counts."""
    turn_on(ann)
    for _ in range(30):
        login_limits.by_phone_code_day.check_and_record(ann.pk)
        login_limits.by_phone_code.check_and_record(ann.pk)

    def both_blocked():
        return (login_limits.by_phone_code.is_rate_limited(ann.pk),
                login_limits.by_phone_code_day.is_rate_limited(ann.pk))

    with transaction.atomic():
        state.clear(ann.pk)
        transaction.set_rollback(True)
    assert both_blocked() == (True, True)

    with transaction.atomic():
        state.clear(ann.pk)
        assert both_blocked() == (True, True)
    assert both_blocked() == (False, False)
