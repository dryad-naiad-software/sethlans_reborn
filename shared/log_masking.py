# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Masks what must not be shown in a log or a program's output (#468, #889).

:func:`mask` replaces, in any text:

* tokens, keys, passwords and codes: by their shape (a client token, a worker token, an enrollment key, a
  ``Bearer`` credential, a private key block) and by the name before them (``password=...``, ``"token": "..."``,
  ``--password ...``), also in the headers a program logs (``"Cookie":["..."]``, ``('Cookie', '...')``);
* password hashes;
* the account name in a home folder (Windows, macOS, Linux) and in a Linux drive folder, the rest of the path stays;
* the host of a network share (``\\\\host\\share``, ``smb://host/share``, ``file://host/share``), and user,
  password and host of an address that holds a password and of a database account (``'user'@'host'``).

Everything a person needs to understand a failed render stays: file names, frame numbers, the program's own
messages, versions, memory addresses and checksums. Three things are left alone because they cannot be told apart from
something else: ``//folder/file`` is Blender's way to write a path beside the scene, a bare IP address looks like a
version number, and a word after the first one of an account name may belong to the sentence, unless the path goes on
or the text ends there.

The time is linear in the length of the text, whatever it holds: every repetition below is bounded, or takes
characters that no other start of the same pattern can take again. Masking a masked text changes nothing.
"""
import re

MASK = "[redacted]"

# Never a bare "pass": "render pass: Combined" is a line of Blender.
_SECRET_NAME = r"(?:token|password|passwd|passphrase|secret|pwd|session[_-]?(?:id|key)|setup[_-]?session" \
               r"|(?:enrollment|api|access|private)[_ -]?key|(?:verify|pairing|enrollment)[_ -]?code|authorization" \
               r"|(?<=[?&-])signature|(?:sftp|ftp|smb|webdav)[_-]pass|config_\w{1,32}_pass|(?<=,)pass)"
# Only these may follow such a word, so that ``secret_door.png: not found`` keeps its message.
_NAME_END = r"(?:[_-]?(?:key|value|text|hash|header)|\d)?"
# In quotes up to the closing one; never past the end of the line. Also ``b'...'``, and quotes that are escaped
# because the whole text is a string in another one (``\\"...\\"``).
_QUOTE = r"""[bur]{0,2}\\{0,3}["']"""
_QUOTED = r"""(?:[bur]{0,2}(?:"(?:[^"\\\r\n]|\\.)*"?|'(?:[^'\\\r\n]|\\.)*'?|\\{1,3}(?:"[^"\r\n]*"?|'[^'\r\n]*'?)))"""
_PLAIN = r"""[^\s"',;}&]"""


def _list_pattern(depth: int) -> str:
    """A list, tuple or dict with up to ``depth`` more inside it, whole; a cut one up to the end of the line.

    Nothing in it can fail once it began, so nothing is tried twice.
    """
    inner = _list_pattern(depth - 1) + "|" if depth else ""
    line_break = rf"[\r\n]{{1,2}}[ \t]{{0,64}}(?={_QUOTE}|[\[({{\])}}])"
    return rf"""[\[({{](?:{inner}{_QUOTED}|{line_break}|[^"'\])}}\r\n])*[\])}}]?"""


# Only one that begins with something in quotes: "token: (see the manual)" is prose.
_LIST = rf"""(?:(?=[\[({{]{{1,4}}\s{{0,64}}{_QUOTE}){_list_pattern(3)}{_PLAIN}*)"""
# A list as headers are logged (``["..."]``), in quotes, else up to a character that ends a value.
_VALUE = rf"(?:{_LIST}|{_QUOTED}|{_PLAIN}+)"
_IS = r"""\\{0,3}["']?\)?[ \t]{0,8}[:=][ \t]{0,8}"""
# "(using password: YES)" is how a database says that a password was sent.
_NAMED = re.compile(rf"(?i)(?!(?<=\(using )password: (?:YES|NO)\))"
                    rf"({_SECRET_NAME}{_NAME_END}{_IS})((?:[\[(]?(?:Bearer|Token|Basic)[ \t]{{1,8}})?{_VALUE})")
# Only with both in quotes, or with a list: a thing in a scene may be called cookie.
_COOKIE = r"(?:HTTP_|set[_-])?cookies?"
_COOKIES = re.compile(rf"""(?i)((?<=["']){_COOKIE}{_IS})({_QUOTED})""")
_COOKIE_LIST = re.compile(rf"(?i)(\b{_COOKIE}{_IS})({_LIST})")
# ``('Authorization', 'Token ...')``: a header as a pair.
_PAIR = re.compile(rf"""(?i)((?<=[(\[])[bu]?["'][\w-]{{0,40}}?(?:{_SECRET_NAME}{_NAME_END}|cookies?)["']"""
                   rf"[ \t]{{0,8}},[ \t]{{0,8}})({_LIST}|{_QUOTED})")
_OPENING = re.compile(r"""(?i)([bur]{0,2})(\\{0,3}["'])""")
_OPTION = re.compile(rf"(?i)((?<=-){_SECRET_NAME}{_NAME_END}[ \t]{{1,8}})(?!-)({_VALUE})")
# ``invalid token: ConnectionRefusedError`` must keep its reason; ``token=abcError`` is a token.
_REASON = re.compile(r"(?:[a-z_]{1,32}\.){0,5}[A-Z][A-Za-z]{0,64}(?:Error|Exception)")
_HASH = re.compile(r"""(?i)\b(?:pbkdf2|argon2|scrypt|bcrypt)\w*\$[^\s"')}\]\\]+""")

# A credential's value holds a digit, so prose after "Token" or "Bearer" is left alone.
_CREDENTIAL = re.compile(r"(?i)\b(Bearer|Token|Basic)[ \t]{1,8}([A-Za-z0-9._~+/=-]{8,})")
_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z ]{0,40}PRIVATE KEY-----.*?(?:-----END [A-Z ]{0,40}PRIVATE KEY-----|\Z)", re.DOTALL)
_CLIENT_TOKEN = re.compile(r"\bsbt_[A-Za-z0-9_-]+")
_WORKER_TOKEN = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{40}(?![0-9A-Za-z])")
_CROCKFORD = "[0-9A-HJKMNP-TV-Z]"
_ENROLLMENT_KEY = re.compile(rf"(?<![0-9A-Za-z-])(?:{_CROCKFORD}{{4}}-?){{3}}{_CROCKFORD}{{4}}(?![0-9A-Za-z-])")
_BEYOND_HEX = re.compile("[G-Z]")  # else it is a memory address, an error code or a number
_CODE = re.compile(rf"((?i:\bcode)[ \t:=]{{1,8}}[\"']?)({_CROCKFORD}{{4}}-?{_CROCKFORD}{{4}})(?![0-9A-Za-z-])")

# ``smb://host/...`` always; of any other address only one that holds ``user:password@``. A password may hold a
# slash; ``host:8080/a@2x.png`` is a port and a file.
_SHARE_URL = re.compile(r"(?i)\b((?:smb|cifs|nfs|afp)://)[^\s/\"'<>]{1,256}")
_LOGIN_URL = re.compile(r"(://)(?:[^\s/\"'<>@]{0,256}|[^\s/\"'<>@:]{1,128}:(?!\d{1,5}/)[^\s\"'<>@]{1,256})@"
                        r"[^\s/\"'<>]{1,256}")
# A database address may hold a password with any character, so it is taken up to its last ``@``.
_DATABASE_URL = re.compile(r"(?i)\b((?:postgres(?:ql)?|mysql|mariadb|mongodb|redis)(?:\+\w{1,32})?://)"
                           r"[^\s\"'<>]{0,512}@[^\s/\"'<>]{1,256}")
_DATABASE_ACCOUNT = re.compile(r"""(["'`])[^"'`\s]{1,64}["'`]@["'`][^"'`\s]{1,255}["'`]""")
# ``file:///path`` and ``file://C:/path`` have no host.
_FILE_URL = re.compile(r"(?i)\b(file:(?://|/{4,5}))(?!localhost\b|[A-Z]:|\[redacted\])[^\s/\\\"'<>]{1,256}")
# One or two characters for each backslash: programs also print paths with every backslash doubled.
_UNC = re.compile(r"""((?:^|(?<=[\s"'=(\[,;<>|])|(?<=\w\w:))\\{2,4}(?:\?\\{1,2}UNC\\{1,2})?)"""
                  r"""(?:[\w][\w.$-]{0,255}(?=\\)|[A-Za-z][\w.-]{2,255}+(?=[\s"',;:)\]]|$))""", re.MULTILINE)

# ``..`` before it: Blender writes the path of a texture from the folder of the scene (``//../../home/...``).
# An account name may hold spaces when the path goes on after it or a quote ends it; at the end of a line, when its
# other words begin with a capital letter.
_WORD = r"[^\\/:*?\"'<>|\s,;)]{1,64}"
_ACCOUNT = (r"(?:[^\\/:*?\"'<>|\r\n]{1,64}(?=[\\/]|[\"'](?!\w))"
            rf"|{_WORD}(?:(?-i:[ ][A-Z\u00c0-\u00de][\w.-]{{0,63}}){{1,3}}(?=[ \t]{{0,8}}(?:[\r\n]|\Z)))?)")
# A path, also right after a one-letter option (``-I/home/...``).
_PATH_START = r"(?:(?<![\w.~-])|(?<=\.\.)|(?<=-[A-Za-z]))"
_SHARED_FOLDERS = r"(?!(?:Public|Shared|Default|All Users)(?![\w.-])|\[redacted\])"
_WINDOWS_HOME = re.compile(rf"(?i)((?:(?:\b|(?<=-[A-Z]))[A-Z]:|\[redacted\]|/[A-Z]|\.\.|/Volumes/[^/\r\n]{{1,64}})"
                           rf"[\\/]{{1,4}}Users[\\/]{{1,4}})"
                           rf"{_SHARED_FOLDERS}{_ACCOUNT}")
_POSIX_HOME = re.compile(rf"({_PATH_START}(?:/Users|(?:/var|/usr|/export)?/home|/run/media)/)"
                         rf"{_SHARED_FOLDERS}{_ACCOUNT}")
# ``/media/<account>/<drive>``; the other two are the web addresses of rendered pictures.
_DRIVE = re.compile(rf"({_PATH_START}/media/)(?!(?:assets|sequences|\[redacted\])/){_WORD}(?=/[^/\s])")


def _mask_value(match) -> str:
    name, value = match.groups()
    if name.rstrip().endswith(":") and _REASON.fullmatch(value):
        return match.group(0)
    opening = _OPENING.match(value)
    if opening is None:
        return f"{name}{MASK}"
    prefix, quote = opening.groups()
    return f"{name}{prefix}{quote}{MASK}{quote}"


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
    (_HASH, MASK),
    (_COOKIES, _mask_value),
    (_COOKIE_LIST, _mask_value),
    (_PAIR, _mask_value),
    (_NAMED, _mask_value),
    (_OPTION, _mask_value),
    (_CREDENTIAL, _mask_credential),
    (_CLIENT_TOKEN, MASK),
    (_WORKER_TOKEN, MASK),
    (_ENROLLMENT_KEY, _mask_enrollment_key),
    (_CODE, _mask_code),
    (_SHARE_URL, rf"\g<1>{MASK}"),
    (_FILE_URL, rf"\g<1>{MASK}"),
    (_DATABASE_URL, rf"\g<1>{MASK}"),
    (_DATABASE_ACCOUNT, rf"\g<1>{MASK}\g<1>@\g<1>{MASK}\g<1>"),
    (_LOGIN_URL, rf"\g<1>{MASK}"),
    (_UNC, rf"\g<1>{MASK}"),
    (_WINDOWS_HOME, rf"\g<1>{MASK}"),
    (_POSIX_HOME, rf"\g<1>{MASK}"),
    (_DRIVE, rf"\g<1>{MASK}"),
)


# Colour codes would split a secret from its name; the rest could reorder what a reader sees, or steer a terminal.
_COLOUR = re.compile(r"\x1b\[[0-9;?]{0,32}[ -/]{0,4}[@-~]")
_UNSEEN = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u061c\u200b-\u200f\u2028-\u202e\u2060-\u2064\u2066-\u2069\ufeff"
                     r"\U000e0000-\U000e007f]")


def readable(text: str) -> str:
    """``text`` without colour codes, and with other control and direction characters written out (``\\x07``).

    Every line ends with ``\\n``: after a lone ``\\r`` a terminal would write over what came before.
    """
    text = _COLOUR.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return _UNSEEN.sub(lambda match: ascii(match.group())[1:-1], text)


def mask(text: str) -> str:
    """Return ``text`` with every secret, account name and share host replaced by ``MASK``."""
    for pattern, replacement in _STEPS:
        text = pattern.sub(replacement, text)
    return text
