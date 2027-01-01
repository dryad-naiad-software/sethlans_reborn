# syntax=docker/dockerfile:1.4
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
# SPDX-License-Identifier: GPL-2.0-or-later

FROM nvidia/cuda:12.6.0-runtime-ubuntu24.04

ARG DEBIAN_FRONTEND=noninteractive

# TARGETARCH is populated by BuildKit/buildx during multi-arch builds
# (values: amd64, arm64). Used to select the correct pre-fetched Caddy
# binary from the build context's .tmp/caddy/linux-<arch>/ directory.
# The worker agent runs it in front of the worker page (HTTPS on 8081).
ARG TARGETARCH

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        python3 python3-venv python3-pip curl xz-utils \
        libegl1 libgl1 libglu1-mesa \
        libx11-6 libxi6 libxrender1 libxkbcommon0 \
        libxxf86vm1 libxfixes3 libxcursor1 \
        libxinerama1 libxrandr2 libsm6 libice6 && \
    apt-get clean && rm -rf /var/lib/apt/lists/* && \
    ln -sf /usr/bin/python3 /usr/bin/python

# Remove the default ubuntu user/group (UID/GID 1000) if present in the base image
RUN userdel -r ubuntu 2>/dev/null || true && \
    groupdel ubuntu 2>/dev/null || true && \
    groupadd -g 1000 sethlans && \
    useradd -u 1000 -g 1000 -m -s /bin/bash sethlans

WORKDIR /app

# Use a virtual environment instead of --break-system-packages
RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY worker/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Caddy is fetched before the build, in CI too.
# TARGETARCH is BuildKit-provided (no default: build with BuildKit).
# Not found? From the repository root, run: python3 tools/fetch_caddy.py
#   --target-dir .tmp/caddy --multi-arch linux-amd64,linux-arm64
COPY --chmod=0755 .tmp/caddy/linux-${TARGETARCH}/caddy /app/.venv-build/caddy/caddy

# Static worker Caddyfile. caddy_supervisor reads SETHLANS_WORKER_CADDYFILE_PATH
# and skips its native template-and-write branch; Caddy resolves the
# {$VAR} placeholders from env at config-load time.
COPY deploy/docker/worker/Caddyfile /etc/caddy/Caddyfile

COPY worker/ /app/

# Repo-root shared/ package — worker imports from shared.cert_utils,
# shared.caddy_supervisor, shared.frozen_paths, and shared.version.
# /app is on sys.path (entrypoint is python /app/run_worker.py) so
# placing shared/ at /app/shared/ resolves the imports the same way
# as source mode. Issue #157.
COPY shared/ /app/shared/

# Repo-root VERSION: shared.version.get_version() reads /app/VERSION (issue #539).
COPY VERSION /app/VERSION

# The licence texts of Python, the installed packages and Caddy (#903), as in the native
# installers. Stops the build when one is missing.
RUN --mount=type=bind,source=packaging,target=/packaging \
    python /packaging/pyinstaller/licence_texts.py /app/licenses

VOLUME ["/data", "/config"]

# PYTHONNOUSERSITE: nothing in the runtime user's writable home joins sys.path.
ENV SETHLANS_WORKER_DATA_DIR=/data \
    PYTHONNOUSERSITE=1 \
    SETHLANS_IDLE_DETECTION_ENABLED=false \
    SETHLANS_WORKER_UI_ENABLED=true \
    NVIDIA_VISIBLE_DEVICES=all \
    NVIDIA_DRIVER_CAPABILITIES=compute,utility \
    SETHLANS_WORKER_CADDYFILE_PATH=/etc/caddy/Caddyfile

EXPOSE 8081

RUN mkdir -p /data /config && chown -R sethlans:sethlans /data /config
USER sethlans

# -k: self-signed cert, localhost-only probe -- do not cargo-cult to network calls
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
    CMD curl -fsk https://localhost:8081/api/health/ || exit 1

ENTRYPOINT ["python", "run_worker.py"]
