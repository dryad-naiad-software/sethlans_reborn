# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Unit tests for ``sethlans_manager.admin_fields``: the first admin's
username, email and password-hash rules, shared by setup mode and the
first start (FR-WZ-5, FR-FS-1, FR-FS-2, FR-UA-2). Each rule is tested here
once; the callers' tests only check that they use it. Django's hasher
functions are mocked in the hash cases; no hash is computed.
"""
import pytest

from sethlans_manager import admin_fields

MAX_NAME = admin_fields.MAX_USERNAME_LENGTH
DOMAIN_189 = "b" * 63 + "." + "c" * 63 + "." + "d" * 61
EMAIL_254 = "a" * 64 + "@" + DOMAIN_189


@pytest.mark.parametrize("username, problem", [
    pytest.param("", "the username is empty", id="empty"),
    pytest.param("a" * MAX_NAME, None, id="150-chars"),
    pytest.param("a" * (MAX_NAME + 1), "longer than 150 characters", id="151-chars"),
    pytest.param("farm admin", "Enter a valid username", id="space"),
])
def test_username_problems(username, problem):
    """FR-FS-1, FR-FS-2, FR-WZ-5: a username Django accepts (letters, digits, @.+-_, at most 150) has no problems."""
    problems = admin_fields.username_problems(username)

    if problem is None:
        assert problems == []
    else:
        assert len(problems) == 1 and problem in problems[0]


@pytest.mark.parametrize("raw, username, problem", [
    pytest.param("  boss\t", "boss", None, id="stripped"),
    pytest.param("ｂoss", "boss", None, id="fullwidth-letter-nfkc"),
    pytest.param("a" * (MAX_NAME - 2) + "ﬃ", "a" * (MAX_NAME - 2) + "ffi", "longer than 150 characters",
                 id="length-checked-after-nfkc"),
    pytest.param("   ", "", "the username is empty", id="blank"),
])
def test_clean_username(raw, username, problem):
    """FR-FS-1, FR-WZ-5 (review M7): stripped and NFKC-normalized like Django's normalize_username, then checked,
    so the name setup writes is the name the first start creates."""
    cleaned, problems = admin_fields.clean_username(raw)

    assert cleaned == username
    if problem is None:
        assert problems == []
    else:
        assert len(problems) == 1 and problem in problems[0]


@pytest.mark.parametrize("email, problems", [
    pytest.param("", [], id="empty-allowed"),
    pytest.param(EMAIL_254, [], id="254-chars"),
    pytest.param(EMAIL_254 + "d", ["SETHLANS_ADMIN_EMAIL is longer than 254 characters"], id="255-chars"),
    pytest.param("not-an-email", ["SETHLANS_ADMIN_EMAIL is not a valid email address"], id="invalid"),
])
def test_email_problems(email, problems):
    """FR-FS-1, FR-FS-2: an email may be empty; otherwise at most 254 characters (User.email) that
    validate_email accepts, the problem named by the caller's label."""
    assert admin_fields.email_problems(email, "SETHLANS_ADMIN_EMAIL") == problems


GOOD_HASH = "pbkdf2_sha256$1000000$c2FsdHNhbHQ$ZGlnZXN0ZGlnZXN0"
DECODED = {"salt": "c2FsdHNhbHQ", "hash": "ZGlnZXN0ZGlnZXN0"}


@pytest.mark.parametrize("password_hash, case, reason", [
    pytest.param(GOOD_HASH, {}, None, id="valid"),
    pytest.param("pbkdf2_sha1$1000000$salt$digest", {}, "does not start with pbkdf2_sha256$", id="wrong-prefix"),
    pytest.param(GOOD_HASH, {"decode": ValueError("bad")}, "unknown format", id="decode-fails"),
    pytest.param(GOOD_HASH, {"default": "argon2"}, "not made with the default hasher", id="other-algorithm"),
    pytest.param(GOOD_HASH, {"usable": False}, "is not usable", id="not-usable"),
    pytest.param(GOOD_HASH, {"decode": {**DECODED, "salt": ""}}, "empty salt or hash", id="empty-salt"),
    pytest.param(GOOD_HASH, {"decode": {**DECODED, "hash": ""}}, "empty salt or hash", id="empty-hash"),
    pytest.param(GOOD_HASH, {"must_update": True}, admin_fields.HASH_OUTDATED, id="must-update"),
])
def test_hash_problems(mocker, password_hash, case, reason):
    """FR-FS-1, FR-UA-2, D6: exact prefix, decodable, default hasher's algorithm, usable, non-empty salt and hash,
    no update needed (same iterations and salt size); one reason, never holding the hash."""
    hasher = mocker.Mock(algorithm="pbkdf2_sha256")
    decode = case.get("decode", DECODED)
    hasher.decode.side_effect = decode if isinstance(decode, Exception) else None
    hasher.decode.return_value = decode
    hasher.must_update.return_value = case.get("must_update", False)
    identify = mocker.patch.object(admin_fields, "identify_hasher", return_value=hasher)
    mocker.patch.object(admin_fields, "get_hasher", return_value=mocker.Mock(algorithm=case.get("default", "pbkdf2_sha256")))
    mocker.patch.object(admin_fields, "is_password_usable", return_value=case.get("usable", True))

    problems = admin_fields.hash_problems(password_hash)

    if reason is None:
        assert problems == []
        hasher.must_update.assert_called_once_with(password_hash)
        return
    assert len(problems) == 1 and reason in problems[0]
    assert password_hash not in problems[0]
    if reason.startswith("does not start"):
        identify.assert_not_called()
