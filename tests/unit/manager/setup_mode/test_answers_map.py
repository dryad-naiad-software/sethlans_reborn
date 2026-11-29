# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``setup_mode.answers_map``: the answers file's keys onto the setup form's answers
(FR-UA-1, FR-UA-7, owner decision 2026-11-29 a). Pure functions; the cards answer is a dict.
"""
import pytest

from sethlans_manager.setup_mode import answers, answers_map

CARD_A = {"address": "0000:01:00.0", "key": "pci:0000:01:00.0", "name": "Card A", "brand": "NVIDIA"}
CARD_B = {"address": "0000:02:00.0", "key": "pci:0000:02:00.0", "name": "Card B", "brand": "NVIDIA"}
CARDS_ANSWER = {"cards": [CARD_A, CARD_B]}

EVERY_KEY = {
    "setup": {"mode": "worker"},
    "paths": {"data_dir": "/srv/sethlans"},
    "server": {"host": "0.0.0.0", "port": "9443"},
    "database": {"engine": "postgresql", "name": "db", "host": "pg", "port": "5432", "user": "u", "password": "p",
                 "tls": "yes", "tls_ca_file": "/ca.pem", "tls_mode": "verify-full"},
    "admin": {"username": "boss", "email": "b@example.com", "password": "pw", "password_hash": "h",
              "keep_existing": "false", "replace_password": "On"},
    "worker": {"compute": "gpu", "cards": "pci:0000:02:00.0", "combine": "0", "unreal_enabled": "TRUE",
               "ui_password": "ui", "manager_url": "https://farm:8080", "enrollment_key": "KEY"},
    "manager": {"name": "Farm", "keep_enrollment": "no"},
    "launcher": {"start_at_login": "1"},
}
EVERY_FORM = {
    "mode": "worker",
    "data_folder": {"path": "/srv/sethlans"},
    "server": {"host": "0.0.0.0", "port": "9443"},
    "database": {"engine": "postgresql", "name": "db", "host": "pg", "port": "5432", "user": "u", "password": "p",
                 "tls": True, "tls_ca_file": "/ca.pem", "tls_mode": "verify-full"},
    "admin": {"username": "boss", "email": "b@example.com", "password": "pw", "password_hash": "h",
              "keep_existing": False, "replace_password": True},
    "worker": {"compute": "gpu", "cards": [CARD_B["address"]], "combine": False, "unreal_enabled": True,
               "ui_password": "ui"},
    "manager": {"url": "https://farm:8080", "enrollment_key": "KEY", "name": "Farm", "keep_enrollment": False},
    "launcher": {"start_at_login": True},
}


def test_every_key_lands_on_its_form_answer():
    """FR-UA-1, decision 2026-11-29 a: the one mapping table, every key of every section onto the form's shape."""
    form, problems = answers_map.to_form(EVERY_KEY, CARDS_ANSWER)
    assert problems == []
    assert form == EVERY_FORM


def test_the_table_covers_every_key_the_parser_accepts():
    """FR-UA-1: each accepted INI key has a form answer (a *_file arrives as the key it fills)."""
    accepted = {(section, key) for section, keys in answers.KEYS.items() for key in keys}
    files = set(answers.SECRET_FILES)
    assert accepted - files == set(answers_map.MAPPING)


@pytest.mark.parametrize("value", ["maybe", ""])
def test_a_boolean_that_is_not_true_or_false_is_refused(value):
    """FR-UA-1: a true/false key must be one; the problem names the INI key."""
    _form, problems = answers_map.to_form({"worker": {"combine": value}}, None)
    assert problems == ["[worker] combine must be true or false."]


class TestCards:

    @pytest.mark.parametrize("value, addresses", [
        pytest.param("none", [], id="none"),
        pytest.param("ALL", [CARD_A["address"], CARD_B["address"]], id="all"),
        pytest.param(" PCI:0000:02:00.0 , pci:0000:01:00.0", [CARD_B["address"], CARD_A["address"]], id="keys"),
    ])
    def test_choices(self, value, addresses):
        """FR-UA-7: none, all, or a comma list of card keys, sent as the form's card addresses."""
        form, problems = answers_map.to_form({"worker": {"cards": value}}, CARDS_ANSWER)
        assert problems == [] and form == {"worker": {"cards": addresses}}

    def test_all_is_logged_with_the_list(self, mocker):
        """FR-UA-7: ``all`` is logged with the cards it stands for."""
        log = mocker.patch.object(answers_map, "logger")
        answers_map.to_form({"worker": {"cards": "all"}}, CARDS_ANSWER)
        message, listed = log.info.call_args.args
        assert "cards = all" in message
        assert listed == "pci:0000:01:00.0 (Card A), pci:0000:02:00.0 (Card B)"

    @pytest.mark.parametrize("value, problem", [
        pytest.param("pci:0000:09:00.0", "[worker] cards names cards this machine does not have: pci:0000:09:00.0 "
                     "(its card keys: pci:0000:01:00.0, pci:0000:02:00.0).", id="unknown-key"),
        pytest.param("pci:0000:01:00.0,,", "[worker] cards must be none, all or a comma list of card keys.",
                     id="empty-item"),
    ])
    def test_unknown_or_empty_keys_are_refused(self, value, problem):
        """FR-UA-7: an unknown card key is an error listing this machine's keys."""
        _form, problems = answers_map.to_form({"worker": {"cards": value}}, CARDS_ANSWER)
        assert problems == [problem]

    def test_not_used_without_a_cards_answer(self):
        """FR-UA-7: a mode with no worker runs no --setup-cards, and ``cards`` is not used."""
        form, problems = answers_map.to_form({"worker": {"cards": "pci:0000:09:00.0"}}, None)
        assert (form, problems) == ({}, [])


@pytest.mark.parametrize("body, errors", [
    pytest.param({"error": "invalid", "message": "Some answers need fixing.",
                  "fields": {"manager.url": ["Bad URL."], "data_folder.path": ["Not a folder."],
                             "database": ["Could not connect."], "non_field_errors": ["Odd."],
                             "admin.password_hash": ["Not usable."]}},
                 ["[worker] manager_url: Bad URL.", "[paths] data_dir: Not a folder.", "[database]: Could not connect.",
                  "Odd.", "[admin] password_hash: Not usable."], id="fields"),
    pytest.param({"error": "settings_unwritable", "message": "Could not write X."}, ["Could not write X."],
                 id="message-only"),
])
def test_outcome_errors_use_the_ini_names(body, errors):
    """FR-UA-5: the result line's errors name the answers file's keys, not the form's."""
    assert answers_map.outcome_errors(body) == errors
