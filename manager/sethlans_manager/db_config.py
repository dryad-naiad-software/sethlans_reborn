# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
"""
Database configuration builder for ``settings.py``.

Reads the ``[database]`` section of the settings file (``sethlans.ini``,
:func:`shared.settings_file.settings_path`) and constructs
the Django ``DATABASES`` dict.  Environment variables override INI
values.  Docker secrets are supported via the ``_FILE`` suffix
convention.

Priority chain:
    ``SETHLANS_DATABASE_URL`` > individual env vars > settings file > SQLite default

The default SQLite file is in the manager's data folder, never the
settings folder: ``get_data_dir('manager')/db.sqlite3`` in every mode
(from source the data folder defaults to ``manager/``).

Env vars:
    ``SETHLANS_DB_ENGINE``, ``SETHLANS_DB_NAME``, ``SETHLANS_DB_HOST``,
    ``SETHLANS_DB_PORT``, ``SETHLANS_DB_USER``, ``SETHLANS_DB_PASSWORD``,
    ``SETHLANS_MANAGER_DB_CONN_MAX_AGE``

Docker secrets (reads file contents, see ``db_secrets``):
    ``SETHLANS_DB_PASSWORD_FILE`` -- when set, a path that cannot be read
    stops startup; it never falls back.

Phase 4 (Waitress migration) additions
--------------------------------------
* External databases (Postgres / MySQL) get ``CONN_MAX_AGE`` (default
  60 s) and ``CONN_HEALTH_CHECKS=True`` so threaded Waitress request
  handlers reuse connections across requests instead of paying the
  TLS handshake on every request.  The ``conn_max_age`` knob is
  configurable via ``[database] conn_max_age`` in the settings file and
  overridable by ``SETHLANS_MANAGER_DB_CONN_MAX_AGE``.
* SQLite connections now execute the WAL / busy_timeout / synchronous
  PRAGMAs via a ``connection_created`` signal handler registered by
  ``register_connection_hooks()``.  Django's SQLite wrapper
  ``timeout`` option and the ``busy_timeout`` PRAGMA are kept in
  sync (both 30 s) so they do not fight over contended locks.
"""

import configparser
import logging
import os

from sethlans_manager.db_secrets import read_secret_file, warn_if_url_overrides_secrets
from sethlans_manager.db_tls import tls_options, warn_if_url_overrides_tls
from shared.frozen_paths import get_data_dir

logger = logging.getLogger(__name__)

# Engine aliases for user-friendly names in the settings file
_ENGINE_MAP = {
    "sqlite": "django.db.backends.sqlite3",
    "postgresql": "django.db.backends.postgresql",
    "mysql": "django.db.backends.mysql",
}

# Default ports per engine
_DEFAULT_PORTS = {
    "django.db.backends.postgresql": "5432",
    "django.db.backends.mysql": "3306",
}

# Phase 4: reconciled lock-wait window for SQLite.  Both the Django
# wrapper (``OPTIONS.timeout`` — applied on connect) and the
# ``busy_timeout`` PRAGMA (applied on every new connection) must agree;
# otherwise the shorter one wins and the longer one silently does
# nothing.  Keep these in sync when changing either value.
_SQLITE_TIMEOUT_SECONDS = 30
_SQLITE_BUSY_TIMEOUT_MS = _SQLITE_TIMEOUT_SECONDS * 1000

# Issue #225: every ``transaction.atomic()`` on SQLite opens with
# ``BEGIN IMMEDIATE`` (Django 5.1+ ``OPTIONS.transaction_mode``), so it
# takes the write lock up front and waits on ``busy_timeout``.  A
# deferred ``BEGIN`` that reads first and writes later fails at once with
# SQLITE_BUSY_SNAPSHOT in WAL mode when another connection commits in
# between, and ``busy_timeout`` does not cover that case.
_SQLITE_TRANSACTION_MODE = "IMMEDIATE"

# Phase 4: default CONN_MAX_AGE for external DBs (persistent connection
# recycle interval).  60 s is Django's recommended starting point for
# threaded servers and is safe against most firewall idle-kill rules.
_DEFAULT_CONN_MAX_AGE = 60


def _resolve_engine(raw: str) -> str:
    """Map short engine names to full Django backend paths."""
    return _ENGINE_MAP.get(raw.lower(), raw)


def _get_default_sqlite_path() -> str:
    """Return the default SQLite path: ``<manager data folder>/db.sqlite3``."""
    return str(get_data_dir("manager") / "db.sqlite3")


def _resolve_conn_max_age(config: configparser.ConfigParser) -> int:
    """Resolve CONN_MAX_AGE from env var > INI > default.

    Invalid values fall back to the default and emit a warning — a
    misconfigured connection lifetime should never crash startup.
    """
    raw = os.getenv("SETHLANS_MANAGER_DB_CONN_MAX_AGE")
    if raw is None:
        raw = config.get("database", "conn_max_age", fallback="")
    if not raw:
        return _DEFAULT_CONN_MAX_AGE
    try:
        value = int(raw)
        if value < 0:
            raise ValueError("conn_max_age must be >= 0")
        return value
    except (TypeError, ValueError):
        logger.warning(
            "db_config: invalid conn_max_age=%r; falling back to %d",
            raw, _DEFAULT_CONN_MAX_AGE,
        )
        return _DEFAULT_CONN_MAX_AGE


def build_database_config(config: configparser.RawConfigParser) -> dict:
    """Build Django DATABASES dict from config + env vars.

    Parameters
    ----------
    config : configparser.RawConfigParser
        The already-parsed settings file.

    Returns
    -------
    dict
        A ``DATABASES`` dict suitable for ``django.conf.settings``.
    """
    conn_max_age = _resolve_conn_max_age(config)

    # Check for composite DATABASE_URL first (highest priority).
    database_url = os.getenv("SETHLANS_DATABASE_URL")
    if database_url:
        warn_if_url_overrides_tls(config)
        warn_if_url_overrides_secrets()
        return _parse_database_url(database_url, conn_max_age)

    # Read individual env vars, falling back to the settings file [database].
    def _get(key: str, default: str = "") -> str:
        env_key = f"SETHLANS_DB_{key.upper()}"
        val = os.getenv(env_key)
        if val is not None:
            return val
        return config.get("database", key, fallback=default)

    engine_raw = _get("engine", "sqlite")
    engine = _resolve_engine(engine_raw)

    # Password: env var > _FILE secret > ini. A set _FILE is checked even
    # when the env var wins, so a broken secret path is never silent (#383).
    secret = read_secret_file("SETHLANS_DB_PASSWORD_FILE")
    password = os.getenv("SETHLANS_DB_PASSWORD")
    if password is None:
        password = secret
    if password is None:
        password = config.get("database", "password", fallback="")

    if engine == "django.db.backends.sqlite3":
        return _build_sqlite(_get("name", ""))

    name = _get("name")
    host = _get("host")
    port = _get("port", _DEFAULT_PORTS.get(engine, ""))
    user = _get("user")

    databases = _build_external(
        engine, name, host, port, user, password, conn_max_age,
    )
    # TLS keys (tls, tls_ca_file, tls_mode): see db_tls.
    databases["default"]["OPTIONS"].update(tls_options(engine, _get))
    return databases


def _build_sqlite(name: str) -> dict:
    """Build a SQLite DATABASES config.

    ``OPTIONS.timeout`` is the lock-wait the Django SQLite backend
    passes to ``sqlite3.connect()``.  It is deliberately reconciled
    with the ``busy_timeout`` PRAGMA applied by
    ``register_connection_hooks()`` so the two do not fight.

    ``OPTIONS.transaction_mode`` makes ``atomic()`` issue
    ``BEGIN IMMEDIATE`` (issue #225).  The test database is derived
    from this same dict, so the test suites run with it too.
    """
    db_name = name or os.getenv(
        "SETHLANS_DB_NAME",
        _get_default_sqlite_path(),
    )
    return {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": db_name,
            "OPTIONS": {
                "timeout": _SQLITE_TIMEOUT_SECONDS,
                "transaction_mode": _SQLITE_TRANSACTION_MODE,
            },
        },
    }


def _build_external(
    engine: str,
    name: str,
    host: str,
    port: str,
    user: str,
    password: str,
    conn_max_age: int = _DEFAULT_CONN_MAX_AGE,
) -> dict:
    """Build an external database DATABASES config.

    Phase 4: adds ``CONN_MAX_AGE`` + ``CONN_HEALTH_CHECKS`` so threaded
    Waitress workers recycle connections instead of reconnecting on
    every request.
    """
    options = {}
    if "postgresql" in engine:
        options = {"connect_timeout": 10}
    elif "mysql" in engine:
        options = {"connect_timeout": 10}

    return {
        "default": {
            "ENGINE": engine,
            "NAME": name,
            "HOST": host,
            "PORT": port,
            "USER": user,
            "PASSWORD": password,
            "OPTIONS": options,
            "CONN_MAX_AGE": conn_max_age,
            "CONN_HEALTH_CHECKS": True,
        },
    }


def _parse_database_url(
    url: str,
    conn_max_age: int = _DEFAULT_CONN_MAX_AGE,
) -> dict:
    """Parse a DATABASE_URL string into a DATABASES config.

    Supports: ``sqlite:///path/to/db``, ``postgres://user:pass@host/db``,
    ``mysql://user:pass@host/db``.
    """
    from urllib.parse import urlparse

    parsed = urlparse(url)
    scheme = parsed.scheme.lower()

    engine_map = {
        "sqlite": "django.db.backends.sqlite3",
        "postgres": "django.db.backends.postgresql",
        "postgresql": "django.db.backends.postgresql",
        "mysql": "django.db.backends.mysql",
    }
    engine = engine_map.get(scheme)
    if not engine:
        engine = scheme  # Allow custom engine paths

    if engine == "django.db.backends.sqlite3":
        db_path = parsed.path or _get_default_sqlite_path()
        return _build_sqlite(db_path)

    return _build_external(
        engine=engine,
        name=parsed.path.lstrip("/") if parsed.path else "",
        host=parsed.hostname or "",
        port=str(parsed.port) if parsed.port else "",
        user=parsed.username or "",
        password=parsed.password or "",
        conn_max_age=conn_max_age,
    )


# Phase 4: the ``connection_created`` signal hook that applies SQLite
# WAL / busy_timeout / synchronous PRAGMAs lives in ``db_hooks.py``.
# Importing it here (even conditionally) would pull Django's signal
# framework into this otherwise-pure-function builder.  See
# ``workers.apps.WorkersConfig.ready`` for the registration site.
