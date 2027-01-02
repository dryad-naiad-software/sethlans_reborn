# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""UR-SI-1: the sign-in limits (per address, per username and address, per username), no database, no HTTP."""
import pytest

from workers.rate_limiter import InMemoryRateLimiter
from workers.services import login_limits


@pytest.fixture(autouse=True)
def _clean():
    login_limits.reset()
    yield
    login_limits.reset()


def blocked(address, username):
    return login_limits.record_and_check(address, username).blocked


def test_an_address_is_blocked_after_ten_attempts_at_any_names():
    """UR-SI-1: the 11th attempt of one address is blocked, whatever the names."""
    assert not any(blocked('10.0.0.1', f'name{n}') for n in range(10))
    assert blocked('10.0.0.1', 'name10')


def test_one_address_cannot_lock_a_username_for_other_addresses():
    """UR-SI-1: ten attempts at one name from one address block that address, not the name elsewhere."""
    assert not any(blocked('10.0.0.1', 'ann') for _ in range(10))
    assert blocked('10.0.0.1', 'ann')
    assert not blocked('10.0.0.2', 'ann')


def test_a_username_pair_is_blocked_on_its_own_after_ten():
    """UR-SI-1: ten attempts of one name from one address (the address count aside) block the pair."""
    limiter = login_limits.by_pair
    assert not any(limiter.check_and_record('ann\n10.0.0.1') for _ in range(10))
    assert limiter.check_and_record('ann\n10.0.0.1')


@pytest.mark.parametrize('address_count_cleared', [False, True], ids=['per address', 'per username and address'])
def test_one_ipv6_64_shares_the_sign_in_budget(address_count_cleared):
    """#591: ten attempts from addresses of one /64 block the next one there, not another /64."""
    assert not any(blocked(f'2001:db8:0:1::{n:x}', 'ann') for n in range(10))
    if address_count_cleared:  # leaves only the username-and-address count able to block
        login_limits.by_address.clear()

    assert blocked('2001:db8:0:1::ff', 'ann')
    assert not blocked('2001:db8:0:2::1', 'ann')


def test_a_username_is_capped_across_the_farm_case_insensitively():
    """UR-SI-1: 100 attempts at one name from 100 addresses are free; the 101st is blocked (Ann is ann)."""
    assert not any(blocked(f'10.1.0.{n}', 'Ann' if n % 2 else 'ann') for n in range(100))
    assert blocked('10.1.1.1', 'ann')


def test_a_blocked_address_records_nothing_more():
    """UR-SI-1: attempts blocked at the address do not count against the name."""
    for n in range(10):
        blocked('10.0.0.1', f'name{n}')
    assert all(blocked('10.0.0.1', 'ann') for _ in range(5))
    assert not any(blocked(f'10.2.0.{n}', 'ann') for n in range(100))
    assert blocked('10.2.1.1', 'ann')


def test_a_released_attempt_is_taken_from_every_count_and_resets_nothing():
    """UR-SI-1: 9 failures, 1 success (released) and 1 failure reach the limit as 10 failures would."""
    for n in range(9):
        blocked('10.0.0.1', f'guess{n}')
    login_limits.record_and_check('10.0.0.1', 'ann').release()
    assert not blocked('10.0.0.1', 'guess9')
    assert blocked('10.0.0.1', 'guess10')


def test_right_sign_ins_never_fill_a_count():
    """UR-SI-1: a hundred right sign-ins from one address (an office behind one gateway) are never blocked."""
    for _ in range(100):
        attempt = login_limits.record_and_check('10.0.0.1', 'ann')
        assert not attempt.blocked
        attempt.release()


def test_release_does_not_touch_a_window_that_rolled_over(mocker):
    """UR-SI-1: an attempt released after its window ended takes nothing from the new window."""
    clock = mocker.patch('workers.rate_limiter.time.time', return_value=1000.0)
    limiter = InMemoryRateLimiter(max_attempts=3, window_seconds=300)
    _, old_window = limiter.check_and_record_window('a')
    clock.return_value = 1400.0  # the first window is over
    for _ in range(3):
        limiter.check_and_record_window('a')

    limiter.release('a', old_window)

    assert limiter.check_and_record('a') is True  # the new window still holds its three attempts


def phone(address='10.0.0.1', user_pk=7):
    return login_limits.record_phone_code(address, user_pk)


def test_the_eleventh_phone_code_in_five_minutes_is_blocked_from_any_address():
    """Ten tries at one account's phone code, each from another address; another account is free."""
    assert not any(phone(f'10.3.0.{n}').blocked for n in range(10))
    assert phone('10.3.1.1').blocked
    assert not phone('10.3.1.1', user_pk=8).blocked


def test_thirty_phone_codes_a_day_and_blocked_tries_do_not_use_them_up(mocker):
    """Slow guessing stops at 30 in 24 hours; clicks blocked by the short count are not among them."""
    clock = mocker.patch('workers.rate_limiter.time.time', return_value=1000.0)
    for window in range(3):
        clock.return_value = 1000.0 + window * 301
        assert not any(phone(f'10.4.{window}.{n}').blocked for n in range(10))
        if window < 2:
            assert all(phone(f'10.5.{window}.{n}').blocked for n in range(5))
    clock.return_value = 1000.0 + 3 * 301
    assert phone('10.6.0.1').blocked
    clock.return_value = 1000.0 + login_limits.DAY_SECONDS
    assert not phone('10.6.0.1').blocked


def test_a_blocked_address_does_not_use_up_the_accounts_phone_codes():
    """The address count (shared with the password) is asked first and stops before the account's counts."""
    for n in range(10):
        blocked('10.0.0.1', f'name{n}')
    assert all(phone().blocked for _ in range(10))
    assert not phone('10.0.0.2').blocked


def test_right_phone_codes_never_fill_a_count():
    """Each right code takes back exactly its own try, also from the 24 hours."""
    for _ in range(9):
        phone()
    for _ in range(40):
        attempt = phone()
        assert not attempt.blocked
        attempt.release()
    assert not phone().blocked
    assert phone().blocked


def test_paper_codes_count_by_address_only():
    """Wrong paper codes from many addresses never lock the owner out; one address is blocked after ten."""
    for address in ('10.7.0.1', '10.7.0.2', '10.7.0.3', '10.7.0.4'):
        assert not any(login_limits.record_paper_code(address).blocked for _ in range(10))
        assert login_limits.record_paper_code(address).blocked
    assert not login_limits.record_paper_code('10.7.0.5').blocked
    assert not phone('10.7.0.5').blocked


def test_a_phone_code_try_says_which_limit_refused_and_how_many_the_day_has():
    """The address limit gets another text and no alert; the tenth code of a day raises one."""
    assert [phone(f'10.8.0.{n}').codes_in_day for n in range(10)] == list(range(1, 11))
    of_account = phone('10.8.1.1')
    assert (of_account.blocked, of_account.account_blocked, of_account.codes_in_day) == (True, True, 0)
    for n in range(10):
        blocked('10.8.2.1', f'name{n}')
    of_address = phone('10.8.2.1', user_pk=8)
    assert (of_address.blocked, of_address.account_blocked, of_address.codes_in_day) == (True, False, 0)
