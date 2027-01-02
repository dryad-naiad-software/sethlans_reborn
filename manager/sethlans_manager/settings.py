# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# First: the MySQL driver, password validators, time, language and the
# logging switch, shared with setup mode (``settings_setup``).
from sethlans_manager.settings_base import *  # noqa: F401,F403

import logging  # noqa: E402
import os  # noqa: E402

from shared.frozen_paths import (  # noqa: E402
    get_data_dir,
    get_frontend_dist_dir,
    get_identity_dir,
    is_frozen,
)

# Config-loading machinery lives in ``config_loader`` so ``settings.py``
# stays under the 300-line cap.  See GitHub issue #103.
from sethlans_manager.config_loader import (  # noqa: E402
    BASE_DIR,
    _INSECURE_DEFAULT_KEY,
    _config,
    _config_file_path,
    _get_config,
)


# --- Security Settings ---
# See https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/

SECRET_KEY = _get_config(
    'security', 'secret_key', 'SETHLANS_SECURITY_SECRET_KEY', None
)

_logger = logging.getLogger('django')

if SECRET_KEY is None:
    # No explicit override — fall back to a persisted, auto-generated
    # key in the manager identity folder, which never moves with the
    # data folder. First boot generates it; subsequent boots read it.
    # See workers.services.secret_key.
    from workers.services.secret_key import load_or_create_secret_key
    SECRET_KEY = load_or_create_secret_key(get_identity_dir('manager'))
elif SECRET_KEY == _INSECURE_DEFAULT_KEY:
    # Someone deliberately set the insecure default via env/ini.
    # Warn loudly but don't crash — dev convenience only.
    _logger.warning(
        "SECRET_KEY is set to the known insecure default. Remove the "
        "override from sethlans.ini / SETHLANS_SECURITY_SECRET_KEY to "
        "let the manager auto-generate a unique persisted key."
    )

_debug_raw = _get_config(
    'security', 'debug', 'SETHLANS_SECURITY_DEBUG', 'False'
)
DEBUG = _debug_raw.lower() in ('true', '1', 'yes')

_hosts_raw = _get_config(
    'security', 'allowed_hosts', 'SETHLANS_SECURITY_ALLOWED_HOSTS', '*'
)
ALLOWED_HOSTS = [
    h.strip() for h in _hosts_raw.split(',') if h.strip()
]

# Enrollment key for worker registration
ENROLLMENT_KEY = _get_config(
    'security', 'enrollment_key', 'SETHLANS_SECURITY_ENROLLMENT_KEY', ''
)


# Application definition

INSTALLED_APPS = [
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'whitenoise.runserver_nostatic',   # Must be before staticfiles
    'django.contrib.staticfiles',
    # Third-party apps
    'rest_framework',
    'rest_framework.authtoken',
    'django_filters',
    'drf_spectacular',
    'drf_spectacular_sidecar',         # Swagger UI's files for /api/docs/
    # Your custom apps here
    'workers',
]

AUTHENTICATION_BACKENDS = ['workers.auth_backend.SessionModelBackend']

MIDDLEWARE = [
    # UrlconfOriginMiddleware must run FIRST so that every subsequent
    # middleware (and ultimately the URL resolver) sees the correct
    # per-listener URLconf pinned on the request.  See
    # ``sethlans_manager.middleware.urlconf_origin`` and the
    # waitress-migration-manager spec (Phase 2).
    'sethlans_manager.middleware.urlconf_origin.UrlconfOriginMiddleware',
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'sethlans_manager.middleware.session_mark.SessionMarkMiddleware',
    'sethlans_manager.middleware.password_change.PasswordChangeMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

# --- Waitress listener configuration ---
# Phases 2 and 5 of the Waitress migration.
# Phase 5 promoted Waitress to serve BOTH listeners (public-origin +
# internal-origin) in the same process, both fronted by Caddy.
# Settings surface eagerly so ``UrlconfOriginMiddleware`` can validate
# ``SERVER_PORT`` against a known set and fail closed on unknown ports.
# Full override hierarchy documented in :mod:`waitress_config`.
from shared.loopback_port import internal_port  # noqa: E402

from .waitress_config import resolve_public_port_for_settings  # noqa: E402

WAITRESS_LOOPBACK_PORT_INTERNAL = internal_port(_config_file_path)
WAITRESS_LOOPBACK_PORT_PUBLIC = resolve_public_port_for_settings(_config)

# Header-injection defense — prevent ``X-Forwarded-Port`` /
# ``X-Forwarded-Host`` from short-circuiting the port-based URLconf
# split enforced by ``UrlconfOriginMiddleware``.  Django's defaults are
# already ``False`` but we set them explicitly so a future deployment
# knob can't silently flip them on.
USE_X_FORWARDED_PORT = False
USE_X_FORWARDED_HOST = False

# Caddy terminates TLS in front of plaintext Waitress (Phase 5+).  Without
# this header Django reports ``request.is_secure() == False`` and builds
# ``http://`` absolute URLs for media/asset downloads, which the worker
# then fails to fetch against the HTTPS-only Caddy vhost.  Setting the
# header tells Django to trust Caddy's ``X-Forwarded-Proto: https`` when
# building URLs, CSRF origin, etc.
#
# Safety: Waitress binds 127.0.0.1 only, so no external client can reach
# it directly.  Caddy's ``reverse_proxy`` strips any incoming
# ``X-Forwarded-Proto`` header before setting its own, so an attacker
# cannot spoof ``https`` via the public vhost either.  The header is
# independent of the port-based URLconf split — that reads
# ``SERVER_PORT`` (WSGI environ), which ``X-Forwarded-*`` headers never
# touch.
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

ROOT_URLCONF = 'sethlans_manager.urls'

if is_frozen():
    _template_dir = get_frontend_dist_dir()
else:
    _template_dir = BASE_DIR / 'frontend' / 'dist' / 'browser' / 'browser'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [_template_dir],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
            ],
        },
    },
]

WSGI_APPLICATION = 'sethlans_manager.wsgi.application'


# Database
# https://docs.djangoproject.com/en/5.2/ref/settings/#databases
# Hierarchy: env vars > settings file [database] > SQLite default
from .db_config import build_database_config  # noqa: E402
DATABASES = build_database_config(_config)


# Password validators, hashers, time and language: ``settings_base``.


# Static files (CSS, JavaScript, Images)
# https://docs.djangoproject.com/en/5.2/howto/static-files/

STATIC_URL = 'static/'
# Database, media, static files and logs share one data folder in every
# mode (shared.frozen_paths.get_data_dir; manager/ by default from source).
STATIC_ROOT = get_data_dir('manager') / 'staticfiles'
if is_frozen():
    _FRONTEND_DIST = get_frontend_dist_dir()
else:
    _FRONTEND_DIST = (
        BASE_DIR / 'frontend' / 'dist' / 'browser' / 'browser'
    )

STATICFILES_DIRS = [_FRONTEND_DIST] if _FRONTEND_DIST.is_dir() else []
if not STATICFILES_DIRS:
    _logger.warning(
        "STATICFILES_DIRS is empty — frontend dist directory "
        "not found at %s", _FRONTEND_DIST,
    )

# Serve Angular dist files (JS chunks, CSS) at root URL paths.
# Angular outputs files like /main-xxx.js and /chunk-xxx.js at root level,
# not under /static/. WHITENOISE_ROOT makes these accessible without a prefix.
WHITENOISE_ROOT = _FRONTEND_DIST if _FRONTEND_DIST.is_dir() else None
if WHITENOISE_ROOT is None:
    _logger.warning(
        "WHITENOISE_ROOT is None — frontend dist directory "
        "not found at %s", _FRONTEND_DIST,
    )

# Dev ergonomics — rescan the static-file manifest on every request when
# DEBUG=True or SETHLANS_DEV_MODE=1 so edits to Angular bundles show up
# without a process restart. In production this stays off (the default)
# — whitenoise caches the manifest at process start for speed.
# See waitress-migration-manager spec, Phase 5 "Dev hot-reload".
_dev_mode_env = os.getenv('SETHLANS_DEV_MODE', '').lower() in ('1', 'true', 'yes')
WHITENOISE_AUTOREFRESH = bool(DEBUG or _dev_mode_env)

# --- Logging Configuration ---
# ``LOGGING_CONFIG = None`` (``settings_base``) disables Django's built-in
# logging bootstrap so it never tries to apply ``DEFAULT_LOGGING`` (which
# references ``django.utils.log.AdminEmailHandler`` and the
# ``django.core.mail`` import chain).  In PyInstaller bundles that import
# chain isn't fully collected, which would otherwise crash startup with
# "Unable to configure handler 'mail_admins'".  We call
# ``sethlans_manager.logging_config.configure()`` ourselves after
# ``django.setup()`` — see that module for details.
from .logging_config import LOGGING  # noqa: E402, F401

# --- Media Files (User Uploads) Configuration ---
MEDIA_URL = '/media/'
_default_media_root = str(get_data_dir('manager') / 'media')
MEDIA_ROOT = os.getenv('SETHLANS_MEDIA_ROOT', _default_media_root)
# Cached Blender builds for workers: never under MEDIA_ROOT, which /media/
# serves to anyone (workers.services.blender_cache).
BLENDER_CACHE_ROOT = get_data_dir('manager') / 'blender'
# Uploaded scene files (Blender scenes SC-UP-3): never under MEDIA_ROOT;
# workers download them through GET /api/assets/<id>/scene/ (SC-UP-8).
SCENE_ROOT = get_data_dir('manager') / 'scenes'
# Larger pictures of results, made on request (#873): a cache that may be deleted at any time. Never under
# MEDIA_ROOT, whose start sweep and address rules know only the results themselves.
LARGE_PICTURE_ROOT = get_data_dir('manager') / 'large-pictures'

# --- Session Cookie Configuration ---
SESSION_COOKIE_HTTPONLY = True  # Default, but explicit for clarity
SESSION_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_SECURE = True  # Safe now that HTTPS is enforced
SESSION_EXPIRE_AT_BROWSER_CLOSE = False
SESSION_COOKIE_AGE = 86400  # 24 hours

# --- CSRF Cookie Configuration ---
CSRF_COOKIE_SECURE = True

# --- HSTS ---
SECURE_HSTS_SECONDS = 31536000  # 1 year
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False

# --- DRF Configuration ---
from .drf_config import REST_FRAMEWORK, SPECTACULAR_SETTINGS  # noqa: E402, F401

# Delete old thumbnail files before saving new ones
WORKERS_DELETE_OLD_THUMBNAILS = True

# --- Request Body Limits (issue #260) ---
# Caddy and the Waitress listeners enforce the per-path limits before
# Django runs (``sethlans_manager.body_limits``). This is the last line:
# Django counts only non-file data against it (``request.body``, form
# fields; multipart file parts are excluded), so uploads are unaffected.
# JSON bodies have their path's own limit, in ``parsers.FiniteJSONParser``.
from .body_limits import SMALL_BODY_LIMIT  # noqa: E402
DATA_UPLOAD_MAX_MEMORY_SIZE = SMALL_BODY_LIMIT  # 128 KiB
# Size above which an uploaded file is streamed to a temporary file
# instead of held in memory: Django's default again (#269, Blender scenes
# SC-UP-2). The output-file cap is ``upload_helpers.MAX_UPLOAD_SIZE``.
FILE_UPLOAD_MAX_MEMORY_SIZE = 2_621_440  # 2.5 MB
# Temporary upload files go beside SCENE_ROOT, so storing a scene is a
# rename, never a copy, and never Linux /tmp (which can be tmpfs). Made
# here too, since Django's system check (files.E001) needs it to exist for
# every command; the serving process's start sweep empties it (SC-UP-10).
FILE_UPLOAD_TEMP_DIR = str(get_data_dir('manager') / 'upload-tmp')
try:
    os.makedirs(FILE_UPLOAD_TEMP_DIR, exist_ok=True)
except OSError:  # a read-only data folder: the system check names the folder
    pass
