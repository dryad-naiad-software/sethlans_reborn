# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The unattended-setup answers: an INI file and ``SETHLANS_SETUP_*`` env vars (FR-UA-1, FR-UA-3, D16).

:func:`read_file` reads the answers file once through
``shared.answers_trust.read_checked`` (refused when anyone but this user,
Administrators or SYSTEM, POSIX root or this user, can own, change or read
it). :func:`load` parses it with ``RawConfigParser(interpolation=None)``
(``%`` is literal; there is no ``[DEFAULT]`` section), adds the env vars
and reads every ``*_file`` secret, and returns ``{section: {key: text}}``
with each ``*_file`` replaced by the secret it names. ``answers_map``
turns that into the setup form's answers.

* Sections and keys: :data:`KEYS`. Any other section or key, in the file
  or as an env var, is refused (a misspelt key never goes unnoticed).
* ``SETHLANS_SETUP_{SECTION}_{KEY}`` (any case; the first word after the
  prefix is the section) wins over the file. A group of alternatives
  (:data:`ALTERNATIVES`, e.g. ``password``, ``password_file``,
  ``password_hash``) counts as one answer: when an env var gives any of
  them, the file's are dropped. Two of a group at once are refused.
  ``SETHLANS_SETUP_PORT`` is the launcher's and is ignored. Once read,
  every ``SETHLANS_SETUP_*`` name is removed from ``environ``.
* A ``*_file`` value is an absolute path, read through ``read_checked``
  (at most :data:`MAX_SECRET_BYTES`, UTF-8); one trailing line ending is
  stripped, so ``echo secret > file`` works. Inline values lose their
  surrounding spaces (INI rules); a secret that starts or ends with a
  space needs a ``*_file``.

Every problem is a sentence naming the INI section and key; none quotes
a value or the file's text. An unknown name is shown only when it looks
like a key (:data:`NAME_SHAPE`), so a secret pasted in its place (a
line ``secret = x``, a section ``[secret]``) is never echoed.
"""
import configparser
import os
import re
from typing import Dict, List, Mapping, MutableMapping, Optional, Tuple

from django.views.decorators.debug import sensitive_variables

from shared.answers_trust import CheckedFile, read_checked

ENV_PREFIX = "SETHLANS_SETUP_"
IGNORED_ENV = frozenset({"SETHLANS_SETUP_PORT"})  # the launcher's setup port
MAX_SECRET_BYTES = 8192
NAME_SHAPE = re.compile(r"[a-z][a-z0-9_]{0,39}")  # an unknown name looking like this is shown
NO_DEFAULT_SECTION = "\x00"  # no INI section can be named this, so [DEFAULT] is an ordinary (unknown) one

KEYS: Dict[str, Tuple[str, ...]] = {
    "setup": ("mode",),
    "paths": ("data_dir",),
    "server": ("host", "port"),
    "database": ("engine", "name", "host", "port", "user", "password", "tls", "tls_ca_file", "tls_mode"),
    "admin": ("username", "email", "password", "password_file", "password_hash", "keep_existing",
              "replace_password"),
    "worker": ("manager_url", "enrollment_key", "enrollment_key_file", "ui_password", "ui_password_file",
               "compute", "cards", "combine", "unreal_enabled"),
    "manager": ("name", "keep_enrollment"),
    "launcher": ("start_at_login",),
}
# (section, *_file key) -> (the key it fills, how its problems name it)
SECRET_FILES = {
    ("admin", "password_file"): ("password", "admin password file"),
    ("worker", "ui_password_file"): ("ui_password", "worker page password file"),
    ("worker", "enrollment_key_file"): ("enrollment_key", "enrollment key file"),
}
ALTERNATIVES = (
    ("admin", ("password", "password_file", "password_hash")),
    ("worker", ("ui_password", "ui_password_file")),
    ("worker", ("enrollment_key", "enrollment_key_file")),
)

Values = Dict[str, Dict[str, str]]


def read_file(path) -> CheckedFile:
    """The answers file's bytes, or its problems (FR-UA-3)."""
    return read_checked(path, what="answers file")


def _parse_problem(exc: configparser.Error) -> str:
    """Where the INI is broken; configparser's own text quotes the line, so it is not used."""
    if isinstance(exc, (configparser.DuplicateSectionError, configparser.DuplicateOptionError)):
        section, option = str(exc.section).strip().lower(), getattr(exc, "option", None)
        name = f"[{section}]" if _looks_like_a_name(section) else "a section"
        if option:
            name += f" {option}" if _looks_like_a_name(option) else " a key"
        return f"The answers file gives {name} twice."
    lines = getattr(exc, "errors", None) or [(getattr(exc, "lineno", None), "")]
    numbers = ", ".join(str(number) for number, _text in lines if number is not None)
    return f"The answers file is not a valid INI file (line {numbers})." if numbers else \
        "The answers file is not a valid INI file."


def _looks_like_a_name(name: str) -> bool:
    return NAME_SHAPE.fullmatch(name) is not None


def _section_problem(section: str, where: str) -> str:
    shown = f"[{section}]" if _looks_like_a_name(section) else "an unknown section"
    return f"{where}: {shown} is not a section of the answers file (sections: {', '.join(KEYS)})."


def _key_problem(section: str, key: str, where: str) -> str:
    shown = key if _looks_like_a_name(key) else "an unknown key"
    return f"{where}: {shown} is not a key of [{section}] (keys: {', '.join(KEYS[section])})."


@sensitive_variables("data", "text", "parser", "values")
def parse(data: bytes) -> Tuple[Values, List[str]]:
    """``(values, problems)`` of the answers file's bytes."""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return {}, ["The answers file is not UTF-8 text."]
    parser = configparser.RawConfigParser(interpolation=None, default_section=NO_DEFAULT_SECTION)
    try:
        parser.read_string(text)
    except configparser.Error as exc:
        return {}, [_parse_problem(exc)]
    values: Values = {}
    problems: List[str] = []
    for raw_section in parser.sections():
        section = raw_section.strip().lower()
        if section not in KEYS:
            problems.append(_section_problem(section, "The answers file"))
        elif section in values:
            problems.append(f"The answers file gives [{section}] twice.")
        else:
            values[section] = dict(parser.items(raw_section))
            problems.extend(_key_problem(section, key, "The answers file")
                            for key in values[section] if key not in KEYS[section])
    return values, problems


@sensitive_variables("environ", "values")
def env_values(environ: Mapping[str, str]) -> Tuple[Values, List[str]]:
    """``(values, problems)`` of the ``SETHLANS_SETUP_*`` env vars."""
    values: Values = {}
    problems: List[str] = []
    for name in sorted(name for name in environ if name.upper().startswith(ENV_PREFIX)):
        upper = name.upper()
        if upper in IGNORED_ENV:
            continue
        section, _, key = upper[len(ENV_PREFIX):].lower().partition("_")
        shown = upper if _looks_like_a_name(section) and _looks_like_a_name(key or section) else f"{ENV_PREFIX}*"
        where = f"The environment variable {shown}"
        if section not in KEYS:
            problems.append(_section_problem(section, where))
        elif key not in KEYS[section]:
            problems.append(_key_problem(section, key, where))
        else:
            values.setdefault(section, {})[key] = environ[name]
    return values, problems


@sensitive_variables("from_file", "from_env", "merged")
def merge(from_file: Values, from_env: Values) -> Values:
    """The file's values with the env's on top; an env answer of a group replaces the file's group."""
    merged = {section: dict(keys) for section, keys in from_file.items()}
    for section, group in ALTERNATIVES:
        if any(key in from_env.get(section, {}) for key in group):
            for key in group:
                merged.get(section, {}).pop(key, None)
    for section, keys in from_env.items():
        merged.setdefault(section, {}).update(keys)
    return merged


def alternative_problems(values: Values) -> List[str]:
    """Two or more of one :data:`ALTERNATIVES` group given at once."""
    problems = []
    for section, group in ALTERNATIVES:
        given = [key for key in group if key in values.get(section, {})]
        if len(given) > 1:
            problems.append(f"Give only one of [{section}] {' | '.join(group)}; {', '.join(given)} are given.")
    return problems


@sensitive_variables("data", "secret")
def _secret_from_file(raw_path: str, what: str) -> Tuple[Optional[str], List[str]]:
    path = raw_path.strip()
    if not path or not os.path.isabs(path):
        return None, [f"The {what} must be given as an absolute path."]
    checked = read_checked(path, what=what, limit=MAX_SECRET_BYTES)
    if not checked.ok:
        return None, list(checked.problems)
    try:
        secret = checked.data.decode("utf-8-sig")  # a BOM (PowerShell 5) is never part of the secret
    except UnicodeDecodeError:
        return None, [f"The {what} {path} is not UTF-8 text."]
    for ending in ("\r\n", "\n", "\r"):
        if secret.endswith(ending):
            secret = secret[:-len(ending)]
            break
    if not secret:
        return None, [f"The {what} {path} is empty."]
    return secret, []


@sensitive_variables("values", "secret")
def read_secret_files(values: Values) -> List[str]:
    """Replace each ``*_file`` in ``values`` by the secret it names; the problems (FR-UA-3)."""
    problems: List[str] = []
    for (section, file_key), (target, what) in SECRET_FILES.items():
        raw_path = values.get(section, {}).pop(file_key, None)
        if raw_path is None:
            continue
        secret, found = _secret_from_file(raw_path, what)
        problems.extend(found)
        if secret is not None:
            values[section][target] = secret
    return problems


def drop_env(environ: MutableMapping[str, str]) -> None:
    """Remove every ``SETHLANS_SETUP_*`` name from ``environ``."""
    for name in [name for name in environ if name.upper().startswith(ENV_PREFIX)]:
        environ.pop(name, None)


@sensitive_variables("data", "environ", "from_file", "from_env", "values")
def load(data: bytes, environ: MutableMapping[str, str]) -> Tuple[Values, List[str]]:
    """``(values, problems)`` of the answers file's bytes and the env vars (module doc).

    The ``SETHLANS_SETUP_*`` names are removed from ``environ`` whatever
    the outcome. ``*_file`` secrets are read only when nothing else is
    wrong. The values are usable only when there is no problem (until
    then they may still hold ``*_file`` paths).
    """
    try:
        from_file, problems = parse(data)
        from_env, env_problems = env_values(environ)
    finally:
        drop_env(environ)
    values = merge(from_file, from_env)
    problems = problems + env_problems
    if not problems:
        problems = alternative_problems(values)
    if not problems:
        problems = read_secret_files(values)
    return values, problems


def mode_of(values: Values) -> Optional[str]:
    """The ``[setup] mode`` answer as given (``None`` when there is none)."""
    mode = values.get("setup", {}).get("mode", "").strip()
    return mode or None
