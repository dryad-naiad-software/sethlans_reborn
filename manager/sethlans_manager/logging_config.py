# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

import logging.config
import os
from pathlib import Path

from shared.data_folder import ensure_configured_data_root
from shared.frozen_paths import get_data_dir

# BASE_DIR must match settings.py
BASE_DIR = Path(__file__).resolve().parent.parent

# Alpha development default = DEBUG.  Users never see these logs; they
# live in the per-user data dir and are invaluable for post-mortem
# diagnosis.  An explicit ``DJANGO_LOG_LEVEL=WARNING`` (etc.) still
# wins for scenarios where verbose logging is a nuisance.
LOG_LEVEL = os.getenv('DJANGO_LOG_LEVEL', 'DEBUG').upper()

# The console handler's own level. The launcher sets WARNING for its
# manager child, whose stderr goes to the start-up log file, so that file
# stays small; manager.log keeps the full log. The start-failure
# ``[ERROR]`` lines are print(), not logging, and are not affected.
CONSOLE_LOG_LEVEL_ENV = 'SETHLANS_CONSOLE_LOG_LEVEL'
CONSOLE_LOG_LEVELS = ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL')


def console_log_level(value):
    """``value`` (the env var) as a level name; unset or not a level name is ``DEBUG``."""
    name = (value or '').strip().upper()
    return name if name in CONSOLE_LOG_LEVELS else 'DEBUG'


# Create logs directory if it doesn't exist. Logs live in the manager's
# data folder in every mode (shared.frozen_paths.get_data_dir): the
# per-user folder when installed, manager/ from source, /data in the
# Docker image; SETHLANS_DATA_ROOT and [paths] data_dir move them.
# This is the first folder the manager makes under its data folder, so a
# data folder chosen in setup ([paths] data_dir) is checked and made
# owner-only here first (FR-DF-2); a folder that fails stops the start.
ensure_configured_data_root('manager')
LOGS_DIR = get_data_dir('manager') / 'logs'
LOGS_DIR.mkdir(parents=True, exist_ok=True)

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,  # Keep Django's default loggers

    'formatters': {
        'verbose': {
            'format': (
                '{levelname} {asctime} {module} '
                '{process:d} {thread:d} {message}'
            ),
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
        'simple': {
            'format': '{levelname} {message}',
            'style': '{',
        },
        'standard': {  # Custom format for standard application logs
            'format': '[{asctime}] [{levelname}] [{name}] {message}',
            'style': '{',
            'datefmt': '%Y-%m-%d %H:%M:%S',
        },
    },
    'handlers': {
        'console': {
            'class': 'logging.StreamHandler',
            'formatter': 'standard',
            'level': console_log_level(os.getenv(CONSOLE_LOG_LEVEL_ENV)),
        },
        'file': {
            'class': 'logging.handlers.RotatingFileHandler',
            'filename': LOGS_DIR / 'manager.log',
            'level': 'DEBUG',
            'formatter': 'standard',
            'maxBytes': 1024 * 1024 * 5,  # 5 MB
            'backupCount': 5,
            'encoding': 'utf-8',  # on every system (#895)
            'errors': 'backslashreplace',
        },
    },
    'loggers': {
        '': {
            'handlers': ['console', 'file'],
            'level': LOG_LEVEL,
            'propagate': True,
        },
        'workers': {
            'handlers': ['console', 'file'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django': {
            'handlers': ['console', 'file'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django.request': {
            'handlers': ['console', 'file'],
            'level': LOG_LEVEL,
            'propagate': False,
        },
        'django.server': {
            'handlers': ['console', 'file'],
            'level': 'DEBUG',
            'propagate': False,
        },
        'django.db.backends': {
            # SQL logging at DEBUG is very noisy; keep at INFO unless
            # SETHLANS_LOG_SQL=1 is set to force it down.
            'handlers': ['console', 'file'],
            'level': (
                'DEBUG' if os.getenv('SETHLANS_LOG_SQL') == '1'
                else 'INFO'
            ),
            'propagate': False,
        },
    },
}


def configure():
    """Apply the ``LOGGING`` dict via ``logging.config.dictConfig``.

    This function replaces Django's built-in logging bootstrap.
    Django's ``configure_logging()`` unconditionally applies
    ``DEFAULT_LOGGING`` (which includes a ``mail_admins`` handler using
    ``django.utils.log.AdminEmailHandler``) before the user-level
    ``LOGGING`` dict.  In a PyInstaller bundle, the ``AdminEmailHandler``
    import chain (``django.core.mail`` -> ``email.mime.*`` / ``smtplib``)
    isn't fully collected, so the handler class fails to resolve and
    ``dictConfig(DEFAULT_LOGGING)`` bails out with
    "Unable to configure handler 'mail_admins'".

    To avoid this, ``settings.LOGGING_CONFIG`` is set to ``None`` so
    Django skips its bootstrap, and callers invoke ``configure()``
    explicitly after ``django.setup()``.

    Idempotent — calling this multiple times simply re-applies the same
    configuration via ``dictConfig``, which replaces existing handlers
    on the affected loggers.
    """
    logging.config.dictConfig(LOGGING)
