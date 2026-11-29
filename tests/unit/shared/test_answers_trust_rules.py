# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""FR-UA-3 (owner decision 2026-11-29 b): the pure rules of ``shared.answers_trust.rules``.

One rule for every secret on every OS: only the user, Administrators,
SYSTEM or TrustedInstaller (POSIX: root or the euid) may own, change or
read it. Windows cases use made-up ACE lists, POSIX cases made-up modes.
"""
import pytest

from shared.answers_trust import rules
from shared.answers_trust.rules import PosixAccess, WinAccess, read_problems, write_problems

USER = 'S-1-5-21-1-2-3-1001'
SYSTEM = 'S-1-5-18'
ADMINS = 'S-1-5-32-544'
EVERYONE = 'S-1-1-0'
USERS = 'S-1-5-32-545'
TRUSTED = frozenset({USER, SYSTEM, ADMINS})
FULL = 0x1F01FF
FILE_GENERIC_READ_EXECUTE = 0x1200A9  # "Read & execute": no write bit
READ_CONTROL_SYNCHRONIZE = 0x120000  # no read-data bit
SUBJECT = 'The answers file C:\\x\\answers.ini'
ALLOWED, ALLOWED_OBJECT = 0x0, 0x5
WIN_TRUSTED = 'you, Administrators, SYSTEM or TrustedInstaller'


def _win(*aces, owner=USER):
    return WinAccess(owner, tuple(aces))


OWNER_ONLY = (ALLOWED, 0, FULL, USER), (ALLOWED, 0, FULL, SYSTEM), (ALLOWED, 0, FULL, ADMINS)


class TestWindows:

    @pytest.mark.parametrize('check', [write_problems, read_problems])
    def test_trusted_accounts_only_pass(self, check):
        """FR-UA-3: user, SYSTEM and Administrators with full access is accepted."""
        assert check(_win(*OWNER_ONLY), SUBJECT, TRUSTED) == []

    @pytest.mark.parametrize('check, verb', [(write_problems, 'change'), (read_problems, 'read')])
    def test_null_dacl_fails(self, check, verb):
        """FR-UA-3: a NULL DACL lets anyone do anything, so both checks fail."""
        assert check(WinAccess(USER, None), SUBJECT, TRUSTED) == [
            f'{SUBJECT} has no access list, so anyone can {verb} it; '
            f'only {WIN_TRUSTED} may {verb} it.']

    @pytest.mark.parametrize('owner, problem', [(USERS, 'is owned by Users'), ('', 'has no owner')])
    def test_untrusted_or_missing_owner_fails_the_write_check(self, owner, problem):
        """FR-UA-3: an owner may rewrite the DACL, so an untrusted (or no) owner fails."""
        problems = write_problems(_win(*OWNER_ONLY, owner=owner), SUBJECT, TRUSTED)
        assert problems == [f'{SUBJECT} {problem}; it must belong to {WIN_TRUSTED}.']

    @pytest.mark.parametrize('mask', [rules.GENERIC_WRITE, rules.FILE_APPEND_DATA, rules.WRITE_DAC,
                                      rules.FILE_DELETE_CHILD])
    def test_write_bit_for_another_account_fails(self, mask):
        """FR-UA-3: any write bit granted to an untrusted account is refused."""
        problems = write_problems(_win(*OWNER_ONLY, (ALLOWED, 0, mask, USERS)), SUBJECT, TRUSTED)
        assert problems == [f'{SUBJECT} can be changed by Users; only {WIN_TRUSTED} may change it.']

    def test_read_and_execute_is_not_write(self):
        """FR-UA-3: read-only access for others is not a write problem (it is a read problem)."""
        access = _win(*OWNER_ONLY, (ALLOWED, 0, FILE_GENERIC_READ_EXECUTE, EVERYONE))
        assert write_problems(access, SUBJECT, TRUSTED) == []
        assert read_problems(access, SUBJECT, TRUSTED) == [
            f'{SUBJECT} can be read by Everyone; only {WIN_TRUSTED} may read it.']

    @pytest.mark.parametrize('mask, refused', [(rules.GENERIC_READ, True), (rules.FILE_READ_DATA, True),
                                               (rules.GENERIC_ALL, True), (READ_CONTROL_SYNCHRONIZE, False)])
    def test_read_bits(self, mask, refused):
        """FR-UA-3: GENERIC_READ, GENERIC_ALL and FILE_READ_DATA grant reading; READ_CONTROL does not."""
        problems = read_problems(_win(*OWNER_ONLY, (ALLOWED, 0, mask, USERS)), SUBJECT, TRUSTED)
        assert bool(problems) is refused

    @pytest.mark.parametrize('deny_type', [0x1, 0xC])  # ACCESS_DENIED .. ACCESS_DENIED_CALLBACK_OBJECT
    def test_inherit_only_and_deny_aces_grant_nothing(self, deny_type):
        """FR-UA-3: inherit-only ACEs do not apply to the object; deny ACEs never grant."""
        access = _win(*OWNER_ONLY, (ALLOWED, rules.INHERIT_ONLY_ACE | 0x3, FULL, USERS), (deny_type, 0, FULL, ''))
        assert write_problems(access, SUBJECT, TRUSTED) == []
        assert read_problems(access, SUBJECT, TRUSTED) == []

    @pytest.mark.parametrize('ace_type', [ALLOWED_OBJECT, 0x13])  # an _OBJECT ACE; a type this code does not know
    def test_ace_whose_sid_is_not_read_counts_as_another_account(self, ace_type):
        """FR-UA-3: any ACE type but the deny types grants; with no SID read it fails closed."""
        problems = write_problems(_win(*OWNER_ONLY, (ace_type, 0, FULL, '')), SUBJECT, TRUSTED)
        assert problems == [f'{SUBJECT} can be changed by an account in an access entry of a kind this check '
                            f'does not read; only {WIN_TRUSTED} may change it.']

    @pytest.mark.parametrize('owner, refused', [(USER, False), (USERS, True)])
    def test_owner_rights_is_trusted_only_with_a_trusted_owner(self, owner, refused):
        """FR-UA-3: OWNER RIGHTS stands for the owner (Python's mkdir(mode=0o700) on Windows writes it)."""
        access = _win((ALLOWED, 0, FULL, rules.OWNER_RIGHTS_SID), (ALLOWED, 0, FULL, SYSTEM), owner=owner)
        assert bool(read_problems(access, SUBJECT, TRUSTED)) is refused

    def test_several_accounts_are_named_once_each(self):
        """FR-UA-3: the problem names every untrusted account (the log tells the user what to fix)."""
        access = _win(*OWNER_ONLY, (ALLOWED, 0, FULL, USERS), (ALLOWED, 0, FULL, EVERYONE), (ALLOWED, 0, 0x2, USERS))
        assert write_problems(access, SUBJECT, TRUSTED) == [
            f'{SUBJECT} can be changed by Users and Everyone; only {WIN_TRUSTED} may change it.']


class TestPosix:
    TRUSTED_UIDS = frozenset({0, 1000})

    @pytest.mark.parametrize('uid', [0, 1000])
    def test_owner_only_file_of_root_or_the_user_passes(self, uid):
        """FR-UA-3: mode 0600 owned by root or the euid is accepted."""
        access = PosixAccess(uid, 0o600)
        assert write_problems(access, SUBJECT, self.TRUSTED_UIDS) == []
        assert read_problems(access, SUBJECT, self.TRUSTED_UIDS) == []

    def test_other_owner_fails(self):
        """FR-UA-3: a file owned by another uid is refused."""
        assert write_problems(PosixAccess(1001, 0o600), SUBJECT, self.TRUSTED_UIDS) == [
            f'{SUBJECT} is owned by another account (uid 1001); it must belong to you or root.']

    @pytest.mark.parametrize('mode', [0o620, 0o602])
    def test_group_or_other_write_fails(self, mode):
        """FR-UA-3 / AC-11: a group- or other-writable file is refused."""
        assert write_problems(PosixAccess(1000, mode), SUBJECT, self.TRUSTED_UIDS) == [
            f'{SUBJECT} can be changed by other accounts (mode {mode:04o}); '
            f'remove the group and other write permission.']

    @pytest.mark.parametrize('mode', [0o640, 0o604])
    def test_group_or_other_read_fails(self, mode):
        """FR-UA-3 (decision b): a group- or other-readable secret is refused."""
        assert write_problems(PosixAccess(1000, mode), SUBJECT, self.TRUSTED_UIDS) == []
        assert read_problems(PosixAccess(1000, mode), SUBJECT, self.TRUSTED_UIDS) == [
            f'{SUBJECT} can be read by other accounts (mode {mode:04o}); remove the group and other read permission.']
