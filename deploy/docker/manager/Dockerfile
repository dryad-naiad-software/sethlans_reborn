# syntax=docker/dockerfile:1.4
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# The web dashboard (#299). Its output is plain static files, the same
# for every target, so this stage runs on the build machine's own
# platform (no emulated Node for arm64). Node stays out of the runtime
# image. Node major version as in the CI workflows.
FROM --platform=$BUILDPLATFORM node:24-bookworm-slim AS frontend
WORKDIR /frontend
COPY manager/frontend/package.json manager/frontend/package-lock.json manager/frontend/.npmrc ./
RUN npm ci
COPY manager/frontend/ ./
RUN npm run build

# What the FFmpeg stage and the image itself have in common.
FROM python:3.14-slim-bookworm AS base

# The import check fails the build if a database driver did not install
# (PyMySQL for MySQL and MariaDB, psycopg for PostgreSQL).
COPY manager/requirements.txt /tmp/manager-requirements.txt
RUN pip install --no-cache-dir -r /tmp/manager-requirements.txt && \
    python -c "import pymysql, psycopg"

# The pinned FFmpeg with its licence and notice (#852). The manager's own
# download code fetches it and stops the build when the checksum is not the
# pinned one. This stage runs on the platform the image is for, natively or
# under the emulation the package installs above need as well, so it takes
# that platform's pin, and the program must start there. It copies only what
# the fetch needs (the pins are in parts_check/): other changes keep it cached.
FROM base AS ffmpeg
WORKDIR /build
COPY shared/__init__.py shared/frozen_paths.py shared/http_redirects.py shared/outside_env.py shared/
COPY manager/workers/__init__.py manager/workers/
COPY manager/workers/services/__init__.py manager/workers/services/
COPY manager/workers/services/parts_check/ manager/workers/services/parts_check/
COPY tools/fetch_ffmpeg.py tools/ffmpeg_notice.py tools/
COPY packaging/licenses/ffmpeg/COPYING.GPLv3 /out/
RUN python tools/fetch_ffmpeg.py --target-dir /fetched && \
    install -m 0755 "$(find /fetched -type f -name ffmpeg)" /out/ffmpeg && \
    install -m 0644 /fetched/NOTICE.txt /out/NOTICE.txt && \
    chmod 0644 /out/COPYING.GPLv3

FROM base

# TARGETARCH is populated by BuildKit/buildx during multi-arch builds
# (values: amd64, arm64). Used to select the correct pre-fetched Caddy
# binary from the build context's .tmp/caddy/linux-<arch>/ directory.
ARG TARGETARCH

RUN apt-get update && \
    apt-get install -y --no-install-recommends curl && \
    apt-get clean && rm -rf /var/lib/apt/lists/*

RUN groupadd -g 1000 sethlans && \
    useradd -u 1000 -g 1000 -m -s /bin/bash sethlans

# FFmpeg for the videos (#852): owned by root, outside the volumes, so the
# runtime user can start it but not change it. The manager takes the folder
# from this setting and uses it before any other FFmpeg, except one named in
# sethlans.ini.
COPY --from=ffmpeg /out/ /app/ffmpeg/
ENV SETHLANS_MANAGER_INSTALLED_FFMPEG_DIR=/app/ffmpeg

# Caddy is fetched before the build, in CI too.
# TARGETARCH is BuildKit-provided. Placed where
# shared.frozen_paths.get_caddy_path() resolves in source mode
# (<app root>/.venv-build/caddy/caddy), as in the worker images.
# Not found? From the repository root, run: python3 tools/fetch_caddy.py
#   --target-dir .tmp/caddy --multi-arch linux-amd64,linux-arm64
COPY --chmod=0755 .tmp/caddy/linux-${TARGETARCH}/caddy /app/.venv-build/caddy/caddy

# Static Caddyfile for container operation. The Caddy supervisor sees
# SETHLANS_MANAGER_CADDYFILE_PATH (below) and uses this file verbatim;
# Caddy resolves the {$VAR} placeholders from the env the supervisor
# gives it.
COPY deploy/docker/manager/Caddyfile /etc/caddy/Caddyfile

# Same layout as the source tree: the manager finds the repo-root
# shared/ package as the parent of manager/ (issue #296), and the
# container entrypoint lives in launcher/. The manager builds the
# Blender add-on zip at runtime from blender_addon/sethlans/, with the
# version from VERSION and the repository LICENSE inside the zip; all
# three sit at the app root, as in the source tree.
COPY shared/ /app/shared/
COPY launcher/ /app/launcher/
COPY manager/ /app/manager/
COPY blender_addon/ /app/blender_addon/
COPY unreal_plugin/ /app/unreal_plugin/
COPY LICENSE /app/LICENSE
COPY VERSION /app/VERSION
# Swagger UI (drf-spectacular-sidecar) brings its licence text, but not its notice.
COPY packaging/licenses/swagger-ui-NOTICE.txt /app/licenses/

# Where the settings look for the dashboard from source
# (manager/frontend/dist/browser/browser), and the whole dist folder, as
# the native installers bundle it (it holds 3rdpartylicenses.txt).
COPY --from=frontend /frontend/dist/ /app/manager/frontend/dist/

# The licence texts of Python, the installed packages, the web app and Caddy (#903), as in the native
# installers. Stops the build when one is missing.
RUN --mount=type=bind,source=packaging,target=/packaging \
    python /packaging/pyinstaller/licence_texts.py /app/licenses --web-app /app/manager/frontend/dist

WORKDIR /app/manager

# Volumes for persistent state
VOLUME ["/data", "/config", "/certs"]

# Env defaults for Docker deployment. PYTHONNOUSERSITE keeps the runtime
# user's writable home off sys.path (a planted .pth file there would run
# at every start). DJANGO_LOG_LEVEL=DEBUG turns debug logging back on.
ENV DJANGO_SETTINGS_MODULE=sethlans_manager.settings \
    PYTHONUNBUFFERED=1 \
    PYTHONNOUSERSITE=1 \
    DJANGO_LOG_LEVEL=INFO \
    SETHLANS_DB_NAME=/data/db.sqlite3 \
    SETHLANS_MEDIA_ROOT=/data/media \
    SETHLANS_TLS_CERT_FILE="" \
    SETHLANS_TLS_KEY_FILE="" \
    SETHLANS_SECURITY_DEBUG=false

# All manager state lives in /data (#297): the settings file
# (/data/sethlans.ini, optional), the TLS cert (/data/tls, so the
# fingerprint survives a new container), the secret key file, the
# collected static files (/data/staticfiles) and the logs (/data/logs).
# FFmpeg is downloaded to /data/bin/ffmpeg only when the image's own copy
# does not work; a copy already there is left alone. The manager resolves
# each of these through this one setting. The entrypoint sets /data to 0700.
ENV SETHLANS_MANAGER_DATA_DIR=/data

# Caddy: path to the static Caddyfile (above). Its presence tells the
# Caddy supervisor to use this file instead of writing one.
ENV SETHLANS_MANAGER_CADDYFILE_PATH=/etc/caddy/Caddyfile

EXPOSE 8080

# The runtime user owns the volumes (static files are collected into
# /data/staticfiles on every start). /app/manager itself and the code
# stay root-owned: /app/manager is first on sys.path, and a writable
# code dir would let planted modules run on every restart.
RUN mkdir -p /data /config /certs && \
    chown sethlans:sethlans /data /config /certs
USER sethlans

# Probes the port Caddy listens on: SETHLANS_MANAGER_PORT, else
# /data/sethlans.ini [server] port, else 8080 (#298).
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "/app/launcher/container_healthcheck.py"]

# The entrypoint checks /data is writable (exit 3 with the fix if not),
# runs the manager as a child process, starts Caddy (TLS on 8080 by
# default) in front of the manager's loopback Waitress listeners once the
# manager itself listens (#420), and stops both on SIGTERM. The container exits when the manager does.
ENTRYPOINT ["python", "/app/launcher/container_entrypoint.py"]
