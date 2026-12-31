# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Masks what must not be shown in a log or a program's output (#468, #889).

:func:`mask` replaces, in any text:

* tokens, keys, passwords and codes: by their shape (a client token, a worker token, an enrollment key, a
  ``Bearer`` credential, a private key block) and by the name before them (``password=...``, ``"token": "..."``,
  ``--password ...``);
* the account name in a home folder (Windows, macOS, Linux), the rest of the path stays;
* the host of a network share (``\\\\host\\share``, ``smb://host/share``), and user, password and host of an
  address that holds a password.

Everything a person needs to understand a failed render stays: file names, frame numbers, the program's own
messages, versions, memory addresses and checksums. Two things are left alone because they cannot be told apart from
something else: ``//folder/file`` is Blender's way to write a path beside the scene, and a bare IP address looks
like a version number.

The time is linear in the length of the text, whatever it holds: every repetition below is bounded, or takes
characters that no other start of the same pattern can take again. Masking a masked text changes nothing.
"""
import re

MASK = "[redacted]"

_SECRET_NAME = r"(?:token|password|passwd|passphrase|secret|session[_-]?id|(?:enrollment|api|access|private)[_ -]?key" \
               r"|(?:verify|pairing|enrollment)[_ -]?code|authorization)"
# Only these may follow such a word, so that ``secret_door.png: not found`` keeps its message.
_NAME_END = r"(?:[_-]?(?:key|value|text|hash|header)|\d)?"
# In quotes up to the closing one, else up to a character that ends a value; never past the end of the line.
_VALUE = r"""(?:"(?:[^"\\\r\n]|\\.)*"?|'(?:[^'\\\r\n]|\\.)*'?|[^\s"',;}&]+)"""
_NAMED = re.compile(rf"""(?i)({_SECRET_NAME}{_NAME_END}["']?[ \t]{{0,8}}[:=][ \t]{{0,8}})"""
                    rf"""((?:(?:Bearer|Token|Basic)[ \t]{{1,8}})?{_VALUE})""")
_OPTION = re.compile(rf"(?i)((?<=-){_SECRET_NAME}{_NAME_END}[ \t]{{1,8}})(?!-)({_VALUE})")
# ``invalid token: ConnectionRefusedError`` must keep its reason.
_REASON = re.compile(r"(?:Error|Exception)$")

# A credential's value holds a digit, so prose after "Token" or "Bearer" is left alone.
_CREDENTIAL = re.compile(r"(?i)\b(Bearer|Token|Basic)[ \t]{1,8}([A-Za-z0-9._~+/=-]{8,})")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|\Z)", re.DOTALL)
_CLIENT_TOKEN = re.compile(r"\bsbt_[A-Za-z0-9_-]+")
_WORKER_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{40}(?![0-9A-Za-z])")
_CROCKFORD = "[0-9A-HJKMNP-TV-Z]"
_ENROLLMENT_KEY = re.compile(rf"(?<![0-9A-Za-z-])(?:{_CROCKFORD}{{4}}-?){{3}}{_CROCKFORD}{{4}}(?![0-9A-Za-z-])")
_BEYOND_HEX = re.compile("[G-Z]")  # else it is a memory address, an error code or a number
_CODE = re.compile(rf"((?i:\bcode)[ \t:=]{{1,8}}[\"']?)({_CROCKFORD}{{4}}-?{_CROCKFORD}{{4}})(?![0-9A-Za-z-])")

# ``smb://host/...`` always; of any other address only one that holds ``user:password@``.
_SHARE_URL = re.compile(r"(?i)\b((?:smb|cifs|nfs|afp)://)[^\s/\"'<>]{1,256}")
_LOGIN_URL = re.compile(r"(://)[^\s/\"'<>@]{0,256}@[^\s/\"'<>]{1,256}")
# One or two characters for each backslash: programs also print paths with every backslash doubled.
_UNC = re.compile(r"""((?:^|(?<=[\s"'=(\[,;<>|])|(?<=\w\w:))\\{2,4}(?:\?\\{1,2}UNC\\{1,2})?)[\w][\w.$-]{0,255}(?=\\)""",
                  re.MULTILINE)

# An account name may hold spaces when the path goes on after it.
_ACCOUNT = r"(?:[^\\/:*?\"'<>|\r\n]{1,64}(?=[\\/])|[^\\/:*?\"'<>|\s,;)]{1,64})"
_SHARED_FOLDERS = r"(?!(?:Public|Shared|Default|All Users)(?![\w.-]))"
_WINDOWS_HOME = re.compile(rf"(?i)((?:\b[A-Z]:|\[redacted\]|/[A-Z])[\\/]{{1,4}}Users[\\/]{{1,4}}){_SHARED_FOLDERS}{_ACCOUNT}")
_POSIX_HOME = re.compile(rf"((?<![\w.~-])(?:/Users|(?:/var|/usr|/export)?/home|/run/media)/){_SHARED_FOLDERS}{_ACCOUNT}")


def _mask_value(match) -> str:
    name, value = match.groups()
    if _REASON.search(value):
        return match.group(0)
    quote = value[0] if value[0] in "\"'" else ""
    return f"{name}{quote}{MASK}{quote}"


def _mask_credential(match) -> str:
    kind, value = match.groups()
    return f"{kind} {MASK}" if any(char.isdigit() for char in value) else match.group(0)


def _mask_enrollment_key(match) -> str:
    return MASK if _BEYOND_HEX.search(match.group(0)) else match.group(0)


def _mask_code(match) -> str:
    name, value = match.groups()
    return f"{name}{MASK}" if _BEYOND_HEX.search(value) else match.group(0)


_STEPS = (
    (_PRIVATE_KEY, MASK),
    (_NAMED, _mask_value),
    (_OPTION, _mask_value),
    (_CREDENTIAL, _mask_credential),
    (_CLIENT_TOKEN, MASK),
    (_WORKER_TOKEN, MASK),
    (_ENROLLMENT_KEY, _mask_enrollment_key),
    (_CODE, _mask_code),
    (_SHARE_URL, rf"\g<1>{MASK}"),
    (_LOGIN_URL, rf"\g<1>{MASK}"),
    (_UNC, rf"\g<1>{MASK}"),
    (_WINDOWS_HOME, rf"\g<1>{MASK}"),
    (_POSIX_HOME, rf"\g<1>{MASK}"),
)


def mask(text: str) -> str:
    """Return ``text`` with every secret, account name and share host replaced by ``MASK``."""
    for pattern, replacement in _STEPS:
        text = pattern.sub(replacement, text)
    return text
