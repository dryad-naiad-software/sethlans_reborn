# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
The answers file's keys mapped onto the setup form's answers (FR-UA-1, FR-UA-7, owner decision 2026-11-29 a).

FR-UA-1's names where it gives them; for the four it leaves out, the
form's own key names (``[admin] keep_existing``, ``[admin]
replace_password``, ``[manager] name``, ``[manager] keep_enrollment``).
:data:`MAPPING` is the one table (the README's table is made from it):

=====================================  ==============================  =====
INI ``[section] key`` (env var:        form answer (``validate``)      kind
``SETHLANS_SETUP_SECTION_KEY``)
=====================================  ==============================  =====
``[setup] mode``                       ``mode``                        text
``[paths] data_dir``                   ``data_folder.path``            text
``[server] host``, ``port``            ``server.host``, ``.port``      text
``[database] engine``, ``name``,       ``database.<same key>``         text
``host``, ``port``, ``user``,
``password``, ``tls_ca_file``,
``tls_mode``
``[database] tls``                     ``database.tls``                bool
``[admin] username``, ``email``        ``admin.<same key>``            text
``[admin] password`` |                 ``admin.password``              text
``password_file``
``[admin] password_hash``              ``admin.password_hash``         text
``[admin] keep_existing``,             ``admin.<same key>``            bool
``replace_password``
``[worker] compute``                   ``worker.compute``              text
``[worker] cards``                     ``worker.cards``                cards
``[worker] combine``,                  ``worker.<same key>``           bool
``unreal_enabled``
``[worker] ui_password`` |             ``worker.ui_password``          text
``ui_password_file``
``[worker] manager_url``               ``manager.url``                 text
``[worker] enrollment_key`` |          ``manager.enrollment_key``      text
``enrollment_key_file``
``[manager] name``                     ``manager.name``                text
``[manager] keep_enrollment``          ``manager.keep_enrollment``     bool
``[launcher] start_at_login``          ``launcher.start_at_login``     bool
=====================================  ==============================  =====

(A ``*_file`` is read by ``answers`` and arrives here as the key it fills.)

* bool: ``true``/``false`` (also ``yes``/``no``, ``on``/``off``, ``1``/``0``,
  any case).
* cards (FR-UA-7): ``none``, ``all`` or a comma list of card keys
  (``pci:0000:01:00.0``) from this machine's ``--setup-cards`` answer,
  sent as the cards' addresses as the form does. ``all`` is logged with
  the list. An unknown key is refused. Without a ``--setup-cards`` answer
  (a mode with no worker) ``cards`` is not used.

Field errors from ``validate`` come back keyed by the form's dotted names;
:func:`ini_name` gives the INI name to show instead.
"""
import configparser
import logging
from typing import Dict, List, Optional, Tuple

from django.views.decorators.debug import sensitive_variables

from sethlans_manager.setup_mode.fields import NON_FIELD
from sethlans_manager.setup_mode.worker_form import card_list

logger = logging.getLogger(__name__)

TEXT, BOOL, CARDS = "text", "bool", "cards"


def _same(section: str, kind: str, *keys: str) -> Dict[Tuple[str, str], Tuple[str, str]]:
    return {(section, key): (f"{section}.{key}", kind) for key in keys}


# (INI section, INI key) -> (form answer path, kind)
MAPPING: Dict[Tuple[str, str], Tuple[str, str]] = {
    ("setup", "mode"): ("mode", TEXT),
    ("paths", "data_dir"): ("data_folder.path", TEXT),
    **_same("server", TEXT, "host", "port"),
    **_same("database", TEXT, "engine", "name", "host", "port", "user", "password", "tls_ca_file", "tls_mode"),
    **_same("database", BOOL, "tls"),
    **_same("admin", TEXT, "username", "email", "password", "password_hash"),
    **_same("admin", BOOL, "keep_existing", "replace_password"),
    **_same("worker", TEXT, "compute", "ui_password"),
    ("worker", "cards"): ("worker.cards", CARDS),
    **_same("worker", BOOL, "combine", "unreal_enabled"),
    ("worker", "manager_url"): ("manager.url", TEXT),
    ("worker", "enrollment_key"): ("manager.enrollment_key", TEXT),
    **_same("manager", TEXT, "name"),
    **_same("manager", BOOL, "keep_enrollment"),
    **_same("launcher", BOOL, "start_at_login"),
}
_INI_OF_FORM = {path: f"[{section}] {key}" for (section, key), (path, _kind) in MAPPING.items()}
_INI_OF_SECTION = {"data_folder": "[paths] data_dir", "mode": "[setup] mode", "server": "[server]",
                   "database": "[database]", "admin": "[admin]", "worker": "[worker]", "manager": "[manager]",
                   "launcher": "[launcher]"}
_BOOLEANS = configparser.RawConfigParser.BOOLEAN_STATES
CARDS_NONE, CARDS_ALL = "none", "all"


def ini_name(field: str) -> Optional[str]:
    """The INI name of a form field error key (``None`` for ``non_field_errors``)."""
    if field == NON_FIELD:
        return None
    return _INI_OF_FORM.get(field) or _INI_OF_SECTION.get(field.split(".", 1)[0], field)


def _boolean(value: str, name: str, problems: List[str]) -> Optional[bool]:
    parsed = _BOOLEANS.get(value.strip().lower())
    if parsed is None:
        problems.append(f"{name} must be true or false.")
    return parsed


def cards(value: str, cards_answer: dict, problems: List[str]) -> Optional[List[str]]:
    """The addresses of the cards ``value`` names (FR-UA-7), or ``None`` after a problem."""
    found = card_list(cards_answer)
    choice = value.strip().lower()
    if choice == CARDS_NONE:
        return []
    if choice == CARDS_ALL:
        logger.info("[worker] cards = all: %s", ", ".join(f"{card['key']} ({card['name']})" for card in found)
                    or "this machine has no graphics card the worker can use")
        return [card["address"] for card in found]
    by_key = {card["key"].lower(): card["address"] for card in found if card["key"]}
    keys = [item.strip().lower() for item in choice.split(",")]
    if not all(keys):
        problems.append("[worker] cards must be none, all or a comma list of card keys.")
        return None
    unknown = [key for key in keys if key not in by_key]
    if unknown:
        known = ", ".join(sorted(by_key)) or "none"
        problems.append(f"[worker] cards names cards this machine does not have: {', '.join(unknown)} "
                        f"(its card keys: {known}).")
        return None
    return [by_key[key] for key in keys]


def _put(form: dict, path: str, value) -> None:
    *parents, last = path.split(".")
    target = form
    for part in parents:
        target = target.setdefault(part, {})
    target[last] = value


@sensitive_variables("values", "form", "value")
def to_form(values: Dict[str, Dict[str, str]], cards_answer: Optional[dict]) -> Tuple[dict, List[str]]:
    """``(form answers, problems)`` from the loaded answers (``answers.load``).

    ``cards_answer`` is the fresh ``--setup-cards`` answer in the worker
    modes, else ``None`` (``[worker] cards`` is then not used).
    """
    form: dict = {}
    problems: List[str] = []
    for section, keys in values.items():
        for key, value in keys.items():
            path, kind = MAPPING[(section, key)]
            name = f"[{section}] {key}"
            if kind == BOOL:
                value = _boolean(value, name, problems)
            elif kind == CARDS:
                if cards_answer is None:
                    continue
                value = cards(value, cards_answer, problems)
            if value is not None:
                _put(form, path, value)
    return form, problems


def outcome_errors(body: dict) -> List[str]:
    """One sentence per problem of a refused ``apply_answers`` outcome, with INI names."""
    fields = body.get("fields") if isinstance(body.get("fields"), dict) else {}
    found = []
    for field, messages in fields.items():
        name = ini_name(field)
        found.extend(f"{name}: {message}" if name else str(message) for message in messages)
    if not found:
        found.append(str(body.get("message") or body.get("error") or "Setup was not saved."))
    return found
