# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
``setup_mode.answers``: the answers file and ``SETHLANS_SETUP_*`` env vars (FR-UA-1, FR-UA-3, D16).

``read_checked`` is mocked for the ``*_file`` secrets (its own rules are
tested in ``tests/unit/shared/answers_trust``); the env is a plain dict.
"""
import os

import pytest

from sethlans_manager.setup_mode import answers
from shared.answers_trust import CheckedFile

SECRET = "Plain-Secret-For-Tests-9f2c"
ABS = os.path.abspath("secret.txt")


def _load(text: str, env=None):
    environ = dict(env or {})
    values, problems = answers.load(text.encode("utf-8"), environ)
    return values, problems, environ


class TestFile:

    def test_sections_and_keys_are_read_raw(self):
        """FR-UA-1: RawConfigParser(interpolation=None): ``%`` is literal; keys case-folded; a BOM is fine."""
        values, problems, _env = _load("﻿[Admin]\nUserName = boss\nemail = 100%@example.com\n")
        assert problems == []
        assert values == {"admin": {"username": "boss", "email": "100%@example.com"}}

    @pytest.mark.parametrize("text, problem", [
        pytest.param("[admin]\npasword = x\n", "The answers file: pasword is not a key of [admin]", id="unknown-key"),
        pytest.param("[wizard]\nmode = x\n", "The answers file: [wizard] is not a section", id="unknown-section"),
        pytest.param("[DEFAULT]\nmode = x\n", "The answers file: [default] is not a section", id="no-default"),
        pytest.param("[admin]\nusername = a\nusername = b\n", "gives [admin] username twice", id="duplicate-key"),
        pytest.param("[admin]\n[Admin]\n", "gives [admin] twice", id="duplicate-section-any-case"),
    ])
    def test_unknown_or_repeated_names_are_refused(self, text, problem):
        """FR-UA-1: only the documented sections and keys; a misspelt name is refused, not ignored."""
        _values, problems, _env = _load(text)
        assert len(problems) == 1 and problem in problems[0]

    @pytest.mark.parametrize("text, env, problem", [
        pytest.param(f"[admin]\n{SECRET} = x\n", {}, "The answers file: an unknown key is not a key of [admin]",
                     id="key"),
        pytest.param(f"[{SECRET}]\nmode = x\n", {}, "The answers file: an unknown section is not a section",
                     id="section"),
        pytest.param(f"[admin]\n{SECRET} = a\n{SECRET} = b\n", {}, "The answers file gives [admin] a key twice",
                     id="duplicate-key"),
        pytest.param("[setup]\nmode = manager\n", {f"SETHLANS_SETUP_ADMIN_{SECRET}": "x"},
                     "The environment variable SETHLANS_SETUP_*: an unknown key is not a key of [admin]", id="env"),
    ])
    def test_a_name_that_is_not_key_shaped_is_never_echoed(self, text, env, problem):
        """FR-UA-3, FR-SEC-5: a secret pasted where a name goes (a line ``secret = x``, a section, an env
        name) is refused without being quoted; only key-shaped names are shown."""
        _values, problems, _env = _load(text, env)
        assert len(problems) == 1 and problems[0].startswith(problem)
        assert SECRET.lower() not in problems[0].lower()

    @pytest.mark.parametrize("data, problem", [
        pytest.param(f"password = {SECRET}\n".encode(), "not a valid INI file (line 1)", id="no-section"),
        pytest.param(f"[admin]\n{SECRET}\n".encode(), "not a valid INI file (line 2)", id="bad-line"),
        pytest.param(b"[admin]\nusername = \xff\n", "not UTF-8", id="not-utf8"),
    ])
    def test_broken_file_is_refused_without_quoting_it(self, data, problem):
        """FR-UA-3, FR-SEC-5: the problem names the line, never its text (it may be a secret)."""
        _values, problems = answers.load(data, {})
        assert problem in problems[0] and SECRET not in problems[0]


class TestEnvironment:

    def test_env_wins_and_every_setup_name_is_removed(self):
        """FR-UA-1, D16: SETHLANS_SETUP_{SECTION}_{KEY} wins over the file; once read none stays in the env."""
        env = {"SETHLANS_SETUP_ADMIN_USERNAME": "from-env", "sethlans_setup_database_tls_ca_file": "/ca.pem",
               "SETHLANS_SETUP_PORT": "9443", "OTHER": "kept"}
        values, problems, environ = _load("[admin]\nusername = from-file\nemail = a@example.com\n", env)
        assert problems == []
        assert values == {"admin": {"username": "from-env", "email": "a@example.com"},
                          "database": {"tls_ca_file": "/ca.pem"}}
        assert environ == {"OTHER": "kept"}

    @pytest.mark.parametrize("name, problem", [
        pytest.param("SETHLANS_SETUP_TOKEN", "SETHLANS_SETUP_TOKEN: [token] is not a section", id="unknown-section"),
        pytest.param("SETHLANS_SETUP_ADMIN_PASSWROD", "SETHLANS_SETUP_ADMIN_PASSWROD: passwrod is not a key of [admin]",
                     id="unknown-key"),
    ])
    def test_unknown_env_name_is_refused_and_removed(self, name, problem):
        """FR-UA-1: an unknown SETHLANS_SETUP_* name is a clear error (SETHLANS_SETUP_PORT, the launcher's, is not)."""
        _values, problems, environ = _load("[setup]\nmode = manager\n", {name: SECRET})
        assert len(problems) == 1 and problem in problems[0] and SECRET not in problems[0]
        assert environ == {}

    def test_an_env_answer_replaces_the_files_whole_group(self):
        """FR-UA-1, D16: env password_hash wins over the file's password (one answer, not two given)."""
        values, problems, _env = _load(f"[admin]\npassword = {SECRET}\n",
                                       {"SETHLANS_SETUP_ADMIN_PASSWORD_HASH": "pbkdf2_sha256$x"})
        assert problems == [] and values == {"admin": {"password_hash": "pbkdf2_sha256$x"}}


class TestAlternatives:

    @pytest.mark.parametrize("text, env", [
        pytest.param("[admin]\npassword = a\npassword_hash = b\n", {}, id="file-password-and-hash"),
        pytest.param("[admin]\npassword_file = /a\n",
                     {"SETHLANS_SETUP_ADMIN_PASSWORD": "a", "SETHLANS_SETUP_ADMIN_PASSWORD_HASH": "b"}, id="env-two"),
        pytest.param("[worker]\nenrollment_key = a\nenrollment_key_file = /k\n", {}, id="key-and-key-file"),
    ])
    def test_two_of_a_group_are_refused(self, mocker, text, env):
        """FR-UA-1, FR-UA-2: password | password_file | password_hash (and the worker's pairs) are one answer."""
        reader = mocker.patch.object(answers, "read_checked")
        _values, problems, _env = _load(text, env)
        assert len(problems) == 1 and problems[0].startswith("Give only one of [")
        reader.assert_not_called()


class TestSecretFiles:

    @pytest.mark.parametrize("data, secret", [
        pytest.param(SECRET.encode() + b"\r\n", SECRET, id="crlf-stripped"),
        pytest.param(b"\xef\xbb\xbf" + SECRET.encode() + b"\r\n", SECRET, id="powershell-bom-dropped"),
        pytest.param(SECRET.encode() + b"\n\n", SECRET + "\n", id="one-ending-only"),
        pytest.param(b" " + SECRET.encode(), " " + SECRET, id="spaces-kept"),
    ])
    def test_file_fills_its_key(self, mocker, data, secret):
        """FR-UA-1, FR-UA-3: a *_file is read through read_checked; one trailing line ending is stripped and
        a UTF-8 BOM (PowerShell 5's ``Out-File``) is not part of the secret."""
        reader = mocker.patch.object(answers, "read_checked", return_value=CheckedFile(data, ()))
        values, problems, _env = _load(f"[worker]\nui_password_file = {ABS}\n")
        assert problems == [] and values == {"worker": {"ui_password": secret}}
        reader.assert_called_once_with(ABS, what="worker page password file", limit=answers.MAX_SECRET_BYTES)

    @pytest.mark.parametrize("path, checked, problem", [
        pytest.param(ABS, CheckedFile(None, ("The admin password file X can be read by Everyone.",)),
                     "The admin password file X can be read by Everyone.", id="refused-by-read-checked"),
        pytest.param("relative.txt", None, "The admin password file must be given as an absolute path.",
                     id="relative"),
        pytest.param(ABS, CheckedFile(b"\n", ()), f"The admin password file {ABS} is empty.", id="empty"),
        pytest.param(ABS, CheckedFile(b"\xff", ()), f"The admin password file {ABS} is not UTF-8 text.",
                     id="not-utf8"),
    ])
    def test_refusals_come_through(self, mocker, path, checked, problem):
        """FR-UA-3: read_checked's refusals (or a bad path or content) are the answers' problems."""
        mocker.patch.object(answers, "read_checked", return_value=checked)
        _values, problems, _env = _load(f"[admin]\npassword_file = {path}\n")
        assert problems == [problem]

    def test_files_are_not_read_when_the_answers_are_already_wrong(self, mocker):
        """FR-UA-3: nothing more is opened once the file or env is refused."""
        reader = mocker.patch.object(answers, "read_checked")
        _values, problems, _env = _load(f"[admin]\npassword_file = {ABS}\nbogus = 1\n")
        assert problems and reader.call_count == 0
