# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The worker name rule (worker management WM-NM-3, WM-NM-4): the pure functions
of ``workers/services/worker_names.py``.
"""

import pytest

from workers.services import worker_names as names


class TestCleanWorkerName:
    """WM-NM-3: trim, collapse spaces, then a full match of the allowed set."""

    @pytest.mark.parametrize('raw, cleaned', [
        ('render-01', 'render-01'),
        ('  Render   Box  ', 'Render Box'),
        ('a.b_c (2)', 'a.b_c (2)'),
        ('x', 'x'),
        ('a' * 63, 'a' * 63),
        ('...a', '...a'),
        ('7', '7'),
    ])
    def test_allowed_names_are_cleaned(self, raw, cleaned):
        """WM-NM-3: trimmed, runs of spaces collapsed to one, the rest unchanged."""
        assert names.clean_worker_name(raw) == cleaned

    @pytest.mark.parametrize('raw', [
        '', '   ', '.', '...', ' . ', '. .',
        'a' * 64, 'a' * 62 + '  b',
        'tab\there', 'new\nline', 'nul\x00', 'café', 'a/b', 'a\b', 'a:b', 'a,b', "a'b", 'a=b', 'a<b>',
        '١', 'a​b',
    ])
    def test_refused_names(self, raw):
        """WM-NM-3: empty, only dots and spaces, over 63, control or non-ASCII characters are refused."""
        assert names.clean_worker_name(raw) is None

    @pytest.mark.parametrize('value', [None, 5, 5.0, True, ['a'], {'a': 1}, b'abc'])
    def test_a_non_string_is_refused(self, value):
        """WM-PA-6: a missing or non-string name is refused, never coerced."""
        assert names.clean_worker_name(value) is None

    def test_length_is_checked_after_collapsing(self):
        """WM-NM-3: 63 characters count after the spaces collapse."""
        assert names.clean_worker_name('a' + ' ' * 10 + 'b' * 61) == 'a ' + 'b' * 61

    def test_the_message_names_the_rule(self):
        """WM-NM-3: the refusal message states the 63-character limit."""
        assert '63' in names.NAME_RULE_MESSAGE


class TestNameKey:

    def test_key_is_the_casefold(self):
        """WM-NM-3: uniqueness is case-insensitive through the casefolded key."""
        assert names.name_key('Render Box') == 'render box'
        assert names.name_key('ABC') == names.name_key('abc')


class TestNameFromHostname:
    """WM-NM-4: the name made from an already cleaned hostname."""

    @pytest.mark.parametrize('hostname, name', [
        ('render-01', 'render-01'),
        ('Box.local', 'Box.local'),
        ('a b', 'a b'),
        ('café', 'caf-'),
        ('a/b', 'a-b'),
        ('  x  ', 'x'),
        ('...', 'worker'),
        ('', 'worker'),
        (' . ', 'worker'),
        (None, 'worker'),
    ])
    def test_hostname_to_name(self, hostname, name):
        """WM-NM-4: each hostname becomes its cleaned name, or ``worker`` when nothing is left."""
        assert names.name_from_hostname(hostname) == name

    def test_cut_to_63_and_right_trimmed(self):
        """WM-NM-4: cut to 63 characters, and no trailing space is left after the cut."""
        assert names.name_from_hostname('a' * 100) == 'a' * 63
        assert names.name_from_hostname('a' * 62 + ' b') == 'a' * 62

    def test_the_result_always_satisfies_the_rule(self):
        """WM-NM-4: whatever the hostname, the made name passes the WM-NM-3 rule."""
        for hostname in ('a/b', '...', 'x' * 300, 'z .'):
            assert names.clean_worker_name(names.name_from_hostname(hostname)) is not None


class TestSuffix:
    """WM-NM-4: "<base> (2)" to "<base> (999)", the base cut so the whole fits 63."""

    def test_suffixed_name(self):
        """WM-NM-4: the suffix reads ``<base> (N)`` for 2 to 999."""
        assert names.suffixed_name('ubuntu', 2) == 'ubuntu (2)'
        assert names.suffixed_name('ubuntu', 999) == 'ubuntu (999)'

    def test_base_is_cut_to_fit_and_right_trimmed(self):
        """WM-NM-4: the base is cut so base plus suffix fits 63, with no trailing space."""
        base = 'a' * 58 + ' ' + 'b' * 4
        assert names.suffixed_name(base, 2) == 'a' * 58 + ' (2)'
        assert len(names.suffixed_name('a' * 63, 999)) == 63
        assert names.suffixed_name('a' * 63, 999) == 'a' * 57 + ' (999)'

    def test_candidates_start_with_the_base_then_2_to_999(self):
        """WM-NM-4: candidates run the base, then suffixes 2 to 999."""
        candidates = names.candidate_names('w')
        assert candidates[:3] == ['w', 'w (2)', 'w (3)']
        assert len(candidates) == 999
        assert candidates[-1] == 'w (999)'

    def test_first_free_name_is_the_base_when_free(self):
        """WM-NM-4: a free base is used as it is."""
        assert names.pick_free_name('ubuntu', set()) == 'ubuntu'

    def test_first_free_name_skips_taken_keys_case_insensitively(self):
        """WM-NM-3, WM-NM-4: taken names are compared by casefolded key."""
        taken = {'ubuntu', 'ubuntu (2)', 'ubuntu (4)'}
        assert names.pick_free_name('Ubuntu', taken) == 'Ubuntu (3)'

    def test_all_taken_gives_none(self):
        """WM-NM-4: none free is a refusal (409), reported as ``None``."""
        taken = {names.name_key(candidate) for candidate in names.candidate_names('w')}
        assert names.pick_free_name('w', taken) is None

    def test_999_is_the_last_candidate(self):
        """WM-NM-4: ``(999)`` is the last name offered."""
        taken = {names.name_key(candidate) for candidate in names.candidate_names('w')[:-1]}
        assert names.pick_free_name('w', taken) == 'w (999)'

    def test_the_cut_base_is_compared_by_key(self):
        """WM-NM-4: a cut base and its suffixed form are compared by key."""
        base = 'x' * 63
        taken = {base, names.name_key(names.suffixed_name(base, 2))}
        assert names.pick_free_name(base, taken) == names.suffixed_name(base, 3)
