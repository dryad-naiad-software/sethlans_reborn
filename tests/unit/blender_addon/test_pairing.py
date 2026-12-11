# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Manager address and pairing code rules (BA-NET-2, BA-NET-5; the code rule mirrors BA-MGR-2),
and the fingerprint's display form (BA-NET-3).
"""
import pytest

from blender_addon.sethlans.core import connection, pairing, tls_client

PAGE = connection.CONNECT_PAGE
ADDRESS_TEXT = "Enter the manager's address, like https://192.0.2.10:8080."


class TestAddress:
    @pytest.mark.parametrize('typed, stored', [
        ("https://192.0.2.10:8080", "https://192.0.2.10:8080"),
        ("https://farm.example", "https://farm.example:8080"),
        (" HTTPS://Farm.Example:1/ ", "https://farm.example:1"),
        ("https://[2001:DB8::1]:65535", "https://[2001:db8::1]:65535"),
    ], ids=['ipv4', 'default-port', 'case-slash-port-1', 'ipv6-port-65535'])
    def test_valid_address_is_stored_normalised(self, typed, stored):
        """BA-NET-2: https, a host, a port 1-65535 (8080 by default), stored as https://<host>:<port>."""
        assert pairing.normalize_address(typed) == stored

    @pytest.mark.parametrize('typed', [
        "http://192.0.2.10:8080", "192.0.2.10:8080", "https://", "https://:8080",
        "https://farm.example:0", "https://farm.example:65536", "https://farm.example:80a",
        "https://user@farm.example", "https://farm.example/api", "https://farm.example/?x=1",
        "https://farm.example/#top", None,
    ])
    def test_invalid_address_is_refused_with_the_example_text(self, typed):
        """BA-NET-2: other schemes, no host, ports outside 1-65535, user, path, query or fragment are refused."""
        with pytest.raises(pairing.AddressError) as caught:
            pairing.normalize_address(typed)
        assert caught.value.text == ADDRESS_TEXT


class TestCode:
    @pytest.mark.parametrize('typed, canonical', [
        ("ABCD-EFGH", "ABCDEFGH"),
        ("  abcd efgh ", "ABCDEFGH"),
        ("vwxy-z9mn", "VWXYZ9MN"),
        ("0123-4567", "01234567"),
    ])
    def test_code_is_normalised_like_the_manager(self, typed, canonical):
        """BA-NET-5 step 2 / BA-MGR-2: strip, upper case, drop '-' and spaces; 8 Crockford characters."""
        assert pairing.normalize_code(typed, page=PAGE) == canonical

    @pytest.mark.parametrize('typed', [
        "ABCD-EFG", "ABCD-EFGHJ", "ABCD-EFGI", "ABCD-EFGL", "abcd-efgo", "ABCD-EFGU", "ABCD_EFGH", "", None,
    ], ids=['7-chars', '9-chars', 'I', 'L', 'o', 'U', 'underscore', 'empty', 'none'])
    def test_code_breaking_the_rule_is_refused_without_echoing_it(self, typed):
        """BA-NET-5 / BA-MGR-2: I, L, O, U refused (never substituted), exactly 8 characters; the code is not shown."""
        with pytest.raises(pairing.CodeError) as caught:
            pairing.normalize_code(typed, page=PAGE)
        if typed:
            assert typed.upper().replace('-', '') not in caught.value.text.upper()

    def test_code_text_names_the_page_the_caller_passes(self):
        """#475: the text the Blender user sees is unchanged; the page name comes from the caller."""
        with pytest.raises(pairing.CodeError) as caught:
            pairing.normalize_code("ABC", page=PAGE)
        assert caught.value.text == "Enter the 8-character code from the manager's Connect Blender page."


class TestComputerName:
    @pytest.mark.parametrize('node, name', [
        ("", "Blender"),
        ("studio-pc", "studio-pc"),
        ("n" * 70, "n" * 64),
        ("pc‮\x00name", "pcname"),
    ], ids=['empty', 'plain', 'cut-to-64', 'control-and-bidi'])
    def test_computer_name_sent_at_redeem(self, node, name):
        """BA-NET-5 step 4: platform.node() cut to 64 characters, "Blender" when empty; BA-MGR-4 text rule."""
        assert pairing.computer_name(node, default=connection.COMPUTER_NAME_DEFAULT) == name


def test_fingerprint_shows_as_4_lines_of_4_upper_case_groups():
    """BA-NET-3 display format: upper case, 16 groups of 4 characters, 4 lines of 4 groups."""
    fingerprint = "0123456789abcdef" * 4
    assert tls_client.format_fingerprint(fingerprint) == ["0123 4567 89AB CDEF"] * 4


def test_the_callers_default_name_gets_the_same_cleaning():
    """#475: a default with control characters or over 64 characters is cleaned and cut; an empty one gives "Sethlans"."""
    assert pairing.computer_name("", default="x\x00" + "d" * 70) == "x" + "d" * 63
    assert pairing.computer_name("", default="") == "Sethlans"
