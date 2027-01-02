#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
# SPDX-License-Identifier: GPL-2.0-or-later

# Boot smoke for the manager production Docker image (#296, #297, #298).
#
# Starts the image the way a deployment would (random secret key, named
# volumes for /data, /config and /certs, the port published on loopback)
# and checks, in order:
#
#   A. First container, with the image's own HEALTHCHECK settings:
#      Docker reports "healthy"; https://127.0.0.1:<mapped>/api/health/
#      answers from the runner; `/` serves the web dashboard's index
#      page and its script bundle (#299); nothing is logged at DEBUG
#      (#300); Caddy serves /data/tls/cert.pem; the
#      manager uses the FFmpeg of the image, downloads none and leaves an
#      old copy in /data alone (#852); nothing lands in the
#      runtime user's home; /data is mode 700; the loopback-only status
#      endpoint answers 200 with a JSON object; the Blender build cache
#      runner started with its folder under /data (nothing in the image
#      turns Blender fetching off); the entrypoint started the discovery
#      broadcaster (#416; on the default bridge the announcements stay
#      inside Docker, but the socket setup and the log line are the
#      same); the admin logs in over HTTPS the way the web app does
#      (CSRF cookie, then POST /api/auth/login/ -> 200 and the
#      username; the session cookie works on /api/auth/user/; a wrong
#      password -> 401); the setup routes are gone (GET
#      /api/setup/form/ -> 404); `docker stop` exits 0.
#   B. Recreate (#297): `docker rm`, then a new container on the same
#      volumes. Healthy again, same cert fingerprint, the image's FFmpeg
#      again, state files still in /data,
#      loopback status endpoint answers again. Killing the manager
#      process ends the container (exit 137).
#   C. Other port (#298): SETHLANS_MANAGER_PORT=9443 -> healthy, and
#      HTTPS answers on the mapped 9443. Started as if the image had no
#      FFmpeg: the manager downloads the pinned build into /data, and
#      after a restart uses that copy again (same file, no second
#      download, #611).
#   D. Root-owned bind mount (#297): /data on a host folder owned by
#      root -> the container exits 3 with the chown fix, no traceback.
#   E. No admin (FR-DK-4): a new data volume and no SETHLANS_ADMIN_*
#      -> the container exits 12 and logs why, no traceback. Then the
#      README fallback (`python manage.py createsuperuser` with the
#      entrypoint cleared) creates an admin on that volume.
#   F. MariaDB through PyMySQL: a mariadb container on a user network
#      (started before A so it initialises while A-E run) and a manager
#      with SETHLANS_DB_ENGINE=mysql, the password from
#      SETHLANS_DB_PASSWORD_FILE, and a new data volume. Healthy,
#      /api/health/ answers, the admin from the password file logs in,
#      no SQLite file appears in /data, and the admin's row is in the
#      MariaDB database.
#   G. No network (#852): `--network none` and a new data volume.
#      Healthy; no connection to the outside opens; the manager says it
#      uses the FFmpeg of the image, /data holds no download, and that
#      program makes a readable video with every preset.
#
# Admin (FR-DK-3): containers A-C, F and G get the first admin the way the
# compose file gives it: SETHLANS_ADMIN_USERNAME plus
# SETHLANS_ADMIN_PASSWORD_FILE naming a read-only file mounted under
# /run/secrets/ (as a Compose secret is). A, F and G create the account
# from it (logged by username, the password never logged); B and C
# reuse A's database, where the account exists already. The login
# checks send the password on curl's stdin, never in an argv.
#
# FFmpeg: the image brings its own along (#852). Before the first start a
# stand-in `ffmpeg` (a shell script) is put where an earlier image kept
# its download: A and B require that it stays untouched, and nothing
# appears under the runtime user's home. F gets a stand-in on PATH, which
# must not win over the image's own. Without its own, the manager runs a
# copy in /data only when it matches the pinned archive kept next to it
# (#611): C requires that the stand-in is refused and replaced by ONE real
# download of the pinned build (~150 MB, so this needs the upstream
# release), which is also the check of that fallback.
#
# Containers, volumes, the network and the temporary host folder are
# always removed; logs are printed on failure. Needs docker, curl,
# openssl, awk and timeout (all on GitHub's Ubuntu runners), and pulls
# mariadb:11.4. No GPU.
#
# Usage:
#   tools/manager_boot_smoke.sh <image> [deadline_seconds]
#
# Exit codes: 0 all checks passed, 1 a check failed, 2 usage error.

set -euo pipefail

if [ "$#" -lt 1 ] || [ "$#" -gt 2 ]; then
    echo "Usage: $0 <image> [deadline_seconds]" >&2
    exit 2
fi

IMAGE="$1"
DEADLINE_S="${2:-180}"
PREFIX="sethlans-manager-smoke-${GITHUB_RUN_ID:-local}-$$"
VOLUMES=("${PREFIX}-data" "${PREFIX}-config" "${PREFIX}-certs")
VOLUME_ARGS=(-v "${VOLUMES[0]}:/data" -v "${VOLUMES[1]}:/config" -v "${VOLUMES[2]}:/certs")
# Faster probes for the later containers; the first one keeps the
# image's own HEALTHCHECK timing.
FAST_HEALTH=(--health-interval 5s --health-start-period 60s)
HTTPS_WAIT_S=90
EXIT_WAIT_S=30
LOG_WAIT_S=90
FFMPEG_DOWNLOAD_WAIT_S=300  # step C: the real FFmpeg download
HOME_STATE=/home/sethlans/.local/share/sethlans
CUR=""        # container the helpers below act on
CPORT=8080    # container port Caddy serves on for CUR
HOST_DIR=""   # root-owned host folder for step D
NOADMIN_VOLUME="${PREFIX}-noadmin"
ADMIN_USER="smoke-admin"
ADMIN_SECRET_IN=/run/secrets/sethlans_admin_password
SECRET_DIR=$(mktemp -d)
# Step F: MariaDB on a user network, reached by its network alias.
DB_IMAGE=mariadb:11.4
DB_CTR="${PREFIX}-db"
DB_HOST=mariadb
DB_NAME=sethlans
DB_USER=sethlans
DB_SECRET_IN=/run/secrets/sethlans_db_password
NETWORK="${PREFIX}-net"
F_DATA_VOLUME="${PREFIX}-f-data"   # the step F manager's /data
G_DATA_VOLUME="${PREFIX}-g-data"   # step G: no network
IMAGE_FFMPEG=/app/ffmpeg/ffmpeg
TOOLS_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
EXTRA_LOG_CTR=""  # a second container fail() also shows (step F: MariaDB)
# Admin login checks: session cookies and the response body, kept in
# the 700 folder.
COOKIE_JAR="${SECRET_DIR}/cookies"
LOGIN_BODY_FILE="${SECRET_DIR}/login_body"
LOGIN_CODE=""
LOGIN_BODY=""

remove_host_dir() {
    [ -n "${HOST_DIR}" ] && [ -d "${HOST_DIR}" ] || return 0
    # Root-owned: empty it and hand it back from a root container that
    # mounts only this folder, then remove it on the host.
    docker run --rm --user 0:0 --entrypoint sh -v "${HOST_DIR}:/x" "${IMAGE}" \
        -c "find /x -mindepth 1 -delete && chown $(id -u):$(id -g) /x" >/dev/null 2>&1 || true
    rm -rf "${HOST_DIR}" || true
    HOST_DIR=""
}

cleanup() {
    local n
    for n in a b c d e f g db; do
        # -v: also drop the anonymous volumes of image VOLUMEs left
        # unmounted (and MariaDB's /var/lib/mysql).
        docker rm -fv "${PREFIX}-${n}" >/dev/null 2>&1 || true
    done
    docker network rm "${NETWORK}" >/dev/null 2>&1 || true
    docker volume rm "${VOLUMES[@]}" "${NOADMIN_VOLUME}" "${F_DATA_VOLUME}" "${G_DATA_VOLUME}" >/dev/null 2>&1 || true
    remove_host_dir
    rm -rf "${SECRET_DIR}" || true
}
trap cleanup EXIT
# A cancelled or timed-out CI step sends SIGTERM/SIGINT: exit so the
# EXIT trap still runs.
trap 'exit 143' INT TERM

fail() {
    echo >&2
    echo "FAIL: $*" >&2
    if [ -n "${CUR}" ]; then
        echo "--- logs of ${CUR} ---"
        docker logs "${CUR}" 2>&1 || echo "(could not fetch logs)"
        echo "--- end logs ---"
        echo "--- health-check log ---"
        docker inspect --format '{{json .State.Health}}' "${CUR}" 2>&1 || true
    fi
    if [ -n "${EXTRA_LOG_CTR}" ] && [ "${EXTRA_LOG_CTR}" != "${CUR}" ]; then
        echo "--- last 50 log lines of ${EXTRA_LOG_CTR} ---"
        docker logs --tail 50 "${EXTRA_LOG_CTR}" 2>&1 || echo "(could not fetch logs)"
        echo "--- end logs ---"
    fi
    exit 1
}

state_of() {
    docker inspect --format "$1" "${CUR}" 2>/dev/null || echo "missing"
}

host_port() {
    local hostport
    hostport=$(docker port "${CUR}" "${CPORT}/tcp" | head -n 1)
    echo "${hostport##*:}"
}

https_url() {
    echo "https://127.0.0.1:$(host_port)/api/health/"
}

served_fingerprint() {
    timeout 10 openssl s_client -connect "127.0.0.1:$(host_port)" </dev/null 2>/dev/null \
        | openssl x509 -noout -fingerprint -sha256 2>/dev/null || true
}

stored_fingerprint() {
    docker exec "${CUR}" cat /data/tls/cert.pem \
        | openssl x509 -noout -fingerprint -sha256 2>/dev/null || true
}

start_container() {  # <suffix> <container port> [extra docker run args...]
    CUR="${PREFIX}-$1"
    CPORT="$2"
    shift 2
    docker run -d --name "${CUR}" -e SETHLANS_SECURITY_SECRET_KEY \
        "${ADMIN_ARGS[@]}" "${VOLUME_ARGS[@]}" -p "127.0.0.1::${CPORT}" "$@" "${IMAGE}" >/dev/null \
        || fail "docker run failed"
}

wait_healthy() {
    local end=$((SECONDS + DEADLINE_S)) status health=""
    echo "Waiting up to ${DEADLINE_S}s for ${CUR} to become healthy..."
    while [ "${SECONDS}" -lt "${end}" ]; do
        status=$(state_of '{{.State.Status}}')
        if [ "${status}" != "running" ]; then
            fail "${CUR} is '${status}' (exit code $(state_of '{{.State.ExitCode}}')) before becoming healthy"
        fi
        health=$(state_of '{{if .State.Health}}{{.State.Health.Status}}{{end}}')
        if [ "${health}" = "healthy" ]; then
            echo "OK: ${CUR} healthy (t=${SECONDS}s)"
            return 0
        fi
        sleep 3
    done
    fail "health status '${health}' after ${DEADLINE_S}s, expected 'healthy'"
}

check_https() {
    local body
    body=$(curl -fsSk --max-time 10 "$(https_url)") || fail "GET $(https_url) failed from the runner"
    grep -q '"boot_id"' <<< "${body}" || fail "unexpected /api/health/ body: ${body}"
    echo "OK: $(https_url) -> ${body}"
}

# The web dashboard is in the image (#299): `/` answers the app's index
# page and the script it names is served as JavaScript (a missing file
# would fall through to the index page, as text/html).
check_dashboard() {
    local base page script kind
    base="https://127.0.0.1:$(host_port)"
    page=$(curl -fsSk --max-time 10 "${base}/") || fail "GET ${base}/ failed: no web dashboard"
    grep -q "<app-root" <<< "${page}" || fail "GET / is not the dashboard's index page: ${page:0:500}"
    script=$(grep -oE 'main-[A-Za-z0-9_-]+\.js' <<< "${page}" | head -n 1 || true)
    [ -n "${script}" ] || fail "the index page names no main-*.js bundle"
    kind=$(curl -fsSk --max-time 10 -o /dev/null -w '%{content_type}' "${base}/${script}") \
        || fail "GET ${base}/${script} failed"
    grep -qi "javascript" <<< "${kind}" || fail "/${script} answered '${kind}', expected JavaScript"
    echo "OK: / serves the web dashboard and /${script}"
}

wait_for_exit() {
    local end=$((SECONDS + EXIT_WAIT_S))
    while [ "${SECONDS}" -lt "${end}" ]; do
        [ "$(state_of '{{.State.Status}}')" = "exited" ] && return 0
        sleep 1
    done
    fail "$1"
}

# Wait up to $2 seconds for this container's FFmpeg parts-check result
# and require the source $1 (installed: the image's own; bundled: the
# download in /data).
check_ffmpeg_source() {
    local source="$1" wait_s="$2"
    local end=$((SECONDS + wait_s)) line=""
    while [ "${SECONDS}" -lt "${end}" ]; do
        line=$(docker logs "${CUR}" 2>&1 | grep -m 1 "parts_check: ffmpeg -> status=" || true)
        [ -n "${line}" ] && break
        sleep 2
    done
    [ -n "${line}" ] || fail "no FFmpeg parts-check result in the logs within ${wait_s}s"
    grep -q "status=ready source=${source} " <<< "${line}" \
        || fail "FFmpeg parts check: expected a ready one with source=${source}: ${line}"
    docker exec "${CUR}" test ! -e "${HOME_STATE}" \
        || fail "manager state was written under ${HOME_STATE} instead of /data"
    echo "OK: FFmpeg ready, source=${source}; nothing under the home folder"
}

# #852: the image's own FFmpeg is used and the runtime user cannot change it.
check_ffmpeg_from_image() {
    check_ffmpeg_source installed "${LOG_WAIT_S}"
    docker exec "${CUR}" sh -c "test ! -w ${IMAGE_FFMPEG} && test ! -w $(dirname "${IMAGE_FFMPEG}")" \
        || fail "the runtime user can change ${IMAGE_FFMPEG}"
}

# #852: nothing was downloaded, and the older copy in /data is as it was.
check_stand_in_untouched() {
    local found
    found=$(docker exec "${CUR}" find "$(dirname "${FFMPEG_DIR}")" -type f 2>/dev/null || true)
    [ "${found}" = "${FFMPEG_PATH}" ] || fail "expected only ${FFMPEG_PATH}, found: ${found}"
    docker exec "${CUR}" grep -q "smoke-stand-in" "${FFMPEG_PATH}" || fail "${FFMPEG_PATH} was changed"
    echo "OK: no FFmpeg downloaded; the older copy in /data left alone"
}

# The Blender build cache runner must start like on a native manager,
# with its folder in the data volume. No download is needed for this:
# no worker has registered, so nothing is wanted yet.
check_blender_cache_runner() {
    local end=$((SECONDS + LOG_WAIT_S)) line=""
    while [ "${SECONDS}" -lt "${end}" ]; do
        line=$(docker logs "${CUR}" 2>&1 | grep -m 1 "blender_cache: runner started root=" || true)
        [ -n "${line}" ] && break
        sleep 2
    done
    [ -n "${line}" ] || fail "the Blender cache runner did not start within ${LOG_WAIT_S}s (fetching turned off?)"
    grep -q "root=/data/blender" <<< "${line}" || fail "the Blender cache is not under /data: ${line}"
    echo "OK: Blender cache runner started under /data/blender"
}

# The entrypoint must start the discovery broadcaster once the manager
# has published its params in /data (#416). The broadcaster logs this
# line after its socket setup, before the first send.
check_broadcasting() {
    local end=$((SECONDS + LOG_WAIT_S)) line=""
    while [ "${SECONDS}" -lt "${end}" ]; do
        line=$(docker logs "${CUR}" 2>&1 | grep -m 1 "Broadcasting on 239.150.74.50:8082" || true)
        [ -n "${line}" ] && break
        sleep 2
    done
    [ -n "${line}" ] || fail "the container sent no discovery announcements (#416) within ${LOG_WAIT_S}s"
    echo "OK: discovery broadcaster started: ${line}"
}

# #611: the stand-in was refused, and the binary now in /data is another
# file, installed with its archive.
check_stand_in_replaced() {
    local logs found
    logs=$(docker logs "${CUR}" 2>&1 || true)
    grep -q "is not the pinned build; will redownload" <<< "${logs}" \
        || fail "the FFmpeg stand-in in /data was not refused"
    found=$(docker exec "${CUR}" find "${FFMPEG_DIR}" -type f -name ffmpeg 2>/dev/null || true)
    [ -n "${found}" ] && [ "$(wc -l <<< "${found}")" = "1" ] \
        || fail "expected one ffmpeg under ${FFMPEG_DIR}, found: ${found}"
    if docker exec "${CUR}" grep -q "smoke-stand-in" "${found}"; then
        fail "the FFmpeg stand-in was not replaced"
    fi
    docker exec "${CUR}" test -s "${FFMPEG_DIR}/source-archive.tar.xz" \
        || fail "the pinned archive was not kept in ${FFMPEG_DIR}"
    echo "OK: stand-in refused and replaced by the pinned build: ${found}"
}

# Which file the downloaded FFmpeg is: inode and change time (the archive
# sets the modification time, so that one is the same after a new download).
ffmpeg_id() {
    docker exec "${CUR}" find "${FFMPEG_DIR}" -type f -name ffmpeg -exec stat -c '%i %Z' {} +
}

# #611: after a restart the verified copy in /data is used again.
check_download_reused() {
    local before end
    before=$(ffmpeg_id) || fail "could not read the FFmpeg in ${FFMPEG_DIR}"
    docker restart -t 20 "${CUR}" >/dev/null || fail "docker restart failed"
    wait_healthy
    end=$((SECONDS + LOG_WAIT_S))
    until [ "$(docker logs "${CUR}" 2>&1 | grep -c "parts_check: ffmpeg -> status=ready source=bundled ")" -ge 2 ]; do
        [ "${SECONDS}" -lt "${end}" ] || fail "FFmpeg was not ready again after the restart"
        sleep 2
    done
    [ -n "${before}" ] && [ "$(ffmpeg_id)" = "${before}" ] || fail "FFmpeg in /data was downloaded again"
    echo "OK: the downloaded FFmpeg is used again after a restart, not downloaded again"
}

# Ask the manager's loopback-only status endpoint (internal Waitress
# listener, reachable only from inside the container). The health
# checks reach only the public listener through Caddy, so this is the
# one check that the internal listener came up and serves its route.
check_loopback_status() {
    local out
    out=$(docker exec "${CUR}" python -c '
import json, sys, urllib.request
sys.path[:0] = ["/app/manager", "/app"]
from sethlans_manager.tls_setup import get_config_file_path
from sethlans_manager.waitress_config import get_waitress_internal_port
port = get_waitress_internal_port(get_config_file_path())
url = f"http://127.0.0.1:{port}/api/status/public/"
opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
try:
    with opener.open(url, timeout=10) as resp:
        code = resp.status
        body = resp.read().decode("utf-8", "replace")
except OSError as exc:
    sys.exit(f"GET {url} failed: {exc}")
if code != 200:
    sys.exit(f"GET {url} answered HTTP {code}, expected 200: {body[:200]!r}")
try:
    data = json.loads(body)
except ValueError:
    data = None
if not isinstance(data, dict):
    sys.exit(f"GET {url} did not return a JSON object: {body[:200]!r}")
print(url)
' 2>&1) || fail "loopback status: ${out}"
    echo "OK: ${out} answers 200 with a JSON object"
}

# Log in to CUR the way the web app does: GET /api/auth/csrf/ for the
# csrftoken cookie, then POST /api/auth/login/ with it as X-CSRFToken
# (plus Origin/Referer, as a browser sends) and the cookie jar in
# ${COOKIE_JAR}. Sets LOGIN_CODE (HTTP status) and LOGIN_BODY. The JSON
# body goes in on stdin (printf is a builtin), so the password is never
# in an argv or the log. <good|bad>: the admin's password, or a wrong
# one. Runs in the main shell (not in $(...)) so fail() can dump logs.
login_attempt() {
    local base token
    base="https://127.0.0.1:$(host_port)"
    rm -f "${COOKIE_JAR}" "${LOGIN_BODY_FILE}"
    curl -fsSk --max-time 10 -c "${COOKIE_JAR}" -o /dev/null "${base}/api/auth/csrf/" \
        || fail "GET ${base}/api/auth/csrf/ failed"
    token=$(awk '$6 == "csrftoken" { print $7 }' "${COOKIE_JAR}" 2>/dev/null || true)
    [ -n "${token}" ] || fail "GET /api/auth/csrf/ set no csrftoken cookie"
    LOGIN_CODE=$(
        if [ "$1" = "good" ]; then
            printf '{"username": "%s", "password": "%s"}' "${ADMIN_USER}" "${ADMIN_PASSWORD}"
        else
            printf '{"username": "%s", "password": "%s"}' "${ADMIN_USER}" "wrong-${ADMIN_PASSWORD}"
        fi | curl -sSk --max-time 10 -b "${COOKIE_JAR}" -c "${COOKIE_JAR}" -o "${LOGIN_BODY_FILE}" \
            -w '%{http_code}' -H "Content-Type: application/json" -H "X-CSRFToken: ${token}" \
            -H "Origin: ${base}" -H "Referer: ${base}/" \
            --data-binary @- "${base}/api/auth/login/" || true
    )
    LOGIN_BODY=$(cat "${LOGIN_BODY_FILE}" 2>/dev/null || true)
}

# AC-13: the admin logs in (200 + username), the session cookie it got
# is accepted, and a wrong password is refused with 401.
check_admin_login() {
    local body
    login_attempt good
    [ "${LOGIN_CODE}" = "200" ] || fail "admin login answered HTTP ${LOGIN_CODE}, expected 200: ${LOGIN_BODY}"
    grep -qE "\"username\": ?\"${ADMIN_USER}\"" <<< "${LOGIN_BODY}" \
        || fail "admin login body does not name '${ADMIN_USER}': ${LOGIN_BODY}"
    body=$(curl -fsSk --max-time 10 -b "${COOKIE_JAR}" "https://127.0.0.1:$(host_port)/api/auth/user/") \
        || fail "GET /api/auth/user/ with the login session failed"
    grep -qE "\"username\": ?\"${ADMIN_USER}\"" <<< "${body}" \
        || fail "GET /api/auth/user/ with the login session: ${body}"
    echo "OK: admin '${ADMIN_USER}' logs in (200) and the session works"
    login_attempt bad
    [ "${LOGIN_CODE}" = "401" ] || fail "login with a wrong password answered HTTP ${LOGIN_CODE}, expected 401: ${LOGIN_BODY}"
    grep -q "Wrong username or password" <<< "${LOGIN_BODY}" || fail "unexpected wrong-password body: ${LOGIN_BODY}"
    echo "OK: wrong password -> 401"
    rm -f "${COOKIE_JAR}" "${LOGIN_BODY_FILE}"
}

# AC-13: the running manager has no setup routes (setup mode only).
check_setup_routes_gone() {
    local code
    code=$(curl -sSk --max-time 10 -o /dev/null -w '%{http_code}' \
        "https://127.0.0.1:$(host_port)/api/setup/form/") || true
    [ "${code}" = "404" ] || fail "GET /api/setup/form/ answered HTTP ${code} on the running manager, expected 404"
    echo "OK: GET /api/setup/form/ -> 404 (no setup routes)"
}

# Put the FFmpeg stand-in where the image itself says a downloaded copy
# lives, in the data volume $1 (so the path must resolve under /data).
# Prints the path.
place_ffmpeg_stand_in() {
    docker run --rm --entrypoint python -v "$1:/data" "${IMAGE}" -c '
import sys
sys.path[:0] = ["/app", "/app/manager"]
from shared.frozen_paths import get_data_dir
from workers.services.parts_check.ffmpeg_download_pkg.locate import get_ffmpeg_dir
target = get_ffmpeg_dir(get_data_dir("manager"))
target.mkdir(parents=True, exist_ok=True)
stub = target / "ffmpeg"
stub.write_text("#!/bin/sh\necho ffmpeg version 0-smoke-stand-in\n")
stub.chmod(0o755)
print(stub)
'
}

for vol in "${VOLUMES[@]}"; do
    docker volume create "${vol}" >/dev/null
done

# Random per-run key, passed by name so it stays off the command line.
SETHLANS_SECURITY_SECRET_KEY="$(openssl rand -hex 32)"
export SETHLANS_SECURITY_SECRET_KEY

# The first admin's password as a file, mounted read-only like a Compose
# secret. Made the way docker-compose.yml tells users to: mode 600 and
# owned by the runtime user (uid 1000), never readable by others. The
# folder (from mktemp -d) stays 700; umask 077 keeps the file 600 from
# the moment it is written. The runner is not uid 1000, so a root
# container hands the file over; cleanup can still delete it because
# the runner owns the folder.
ADMIN_PASSWORD="$(openssl rand -base64 24)"
chmod 700 "${SECRET_DIR}"
(umask 077 && printf '%s\n' "${ADMIN_PASSWORD}" > "${SECRET_DIR}/admin_password")
# Step F's database password, made and handed over the same way (the
# manager reads it from SETHLANS_DB_PASSWORD_FILE). Hex, so it needs no
# quoting anywhere. The MariaDB container gets it (and a root password)
# by variable name, so neither is on a command line; both are throwaway.
DB_PASSWORD="$(openssl rand -hex 16)"
(umask 077 && printf '%s\n' "${DB_PASSWORD}" > "${SECRET_DIR}/db_password")
docker run --rm --user 0:0 --entrypoint sh -v "${SECRET_DIR}:/x" "${IMAGE}" \
    -c 'chown 1000:1000 /x/admin_password /x/db_password && chmod 0600 /x/admin_password /x/db_password' \
    || fail "could not hand the password files to uid 1000"
SETHLANS_ADMIN_USERNAME="${ADMIN_USER}"
SETHLANS_ADMIN_PASSWORD_FILE="${ADMIN_SECRET_IN}"
export SETHLANS_ADMIN_USERNAME SETHLANS_ADMIN_PASSWORD_FILE
ADMIN_ARGS=(-e SETHLANS_ADMIN_USERNAME -e SETHLANS_ADMIN_PASSWORD_FILE
            -v "${SECRET_DIR}/admin_password:${ADMIN_SECRET_IN}:ro")
MARIADB_PASSWORD="${DB_PASSWORD}"
MARIADB_ROOT_PASSWORD="$(openssl rand -hex 16)"
export MARIADB_PASSWORD MARIADB_ROOT_PASSWORD
# On GitHub Actions, mask the passwords: if one ever reaches a log,
# fail() prints that log into the public CI output.
if [ -n "${GITHUB_ACTIONS:-}" ]; then
    echo "::add-mask::${ADMIN_PASSWORD}"
    echo "::add-mask::${DB_PASSWORD}"
    echo "::add-mask::${MARIADB_ROOT_PASSWORD}"
fi

FFMPEG_PATH=$(place_ffmpeg_stand_in "${VOLUMES[0]}") || fail "could not place the FFmpeg stand-in"
case "${FFMPEG_PATH}" in
    /data/*) echo "FFmpeg stand-in: ${FFMPEG_PATH}" ;;
    *) fail "image resolves the downloaded FFmpeg outside /data: ${FFMPEG_PATH}" ;;
esac
FFMPEG_DIR=$(dirname "${FFMPEG_PATH}")

# Step F's FFmpeg on PATH: any version >= 8 is taken as the admin's own.
(printf '#!/bin/sh\necho ffmpeg version 8.0-smoke-stand-in\n' > "${SECRET_DIR}/path_ffmpeg")
chmod 0755 "${SECRET_DIR}/path_ffmpeg"

# Step F's MariaDB, started now so its pull and first-run initialisation
# overlap A-E. Same image and health check as the manager-external-db
# job in python-ci.yml. MARIADB_USER gets all rights on MARIADB_DATABASE
# only, as a deployment's own account would.
docker network create "${NETWORK}" >/dev/null || fail "could not create network ${NETWORK}"
docker run -d --name "${DB_CTR}" --network "${NETWORK}" --network-alias "${DB_HOST}" \
    -e MARIADB_ROOT_PASSWORD -e MARIADB_DATABASE="${DB_NAME}" \
    -e MARIADB_USER="${DB_USER}" -e MARIADB_PASSWORD \
    --health-cmd "healthcheck.sh --connect --innodb_initialized" \
    --health-interval 5s --health-timeout 5s --health-retries 30 --health-start-period 30s \
    "${DB_IMAGE}" >/dev/null || fail "could not start ${DB_IMAGE}"
echo "Started ${DB_IMAGE} for step F"

# --- A. first container -------------------------------------------------
echo "== A: first start of ${IMAGE}"
start_container a 8080
wait_healthy
check_https
check_dashboard
fingerprint=$(served_fingerprint)
[ -n "${fingerprint}" ] || fail "could not read the certificate served on port 8080"
[ "${fingerprint}" = "$(stored_fingerprint)" ] || fail "served cert (${fingerprint}) is not /data/tls/cert.pem"
echo "OK: Caddy serves /data/tls/cert.pem (${fingerprint})"
check_admin_login
check_setup_routes_gone
# Read after the logins, so a password logged by them is caught too.
logs=$(docker logs "${CUR}" 2>&1 || true)
grep -q "Created the admin account '${ADMIN_USER}' from SETHLANS_ADMIN_USERNAME" <<< "${logs}" \
    || fail "no admin account created from SETHLANS_ADMIN_USERNAME + SETHLANS_ADMIN_PASSWORD_FILE"
if grep -qF -- "${ADMIN_PASSWORD}" <<< "${logs}"; then
    fail "the admin password appears in the logs"
fi
echo "OK: admin '${ADMIN_USER}' created from the password file; password not logged"
if grep -qF "] [DEBUG] [" <<< "${logs}"; then
    fail "DEBUG log lines in the production image: $(grep -m 3 -F "] [DEBUG] [" <<< "${logs}")"
fi
check_ffmpeg_from_image
check_stand_in_untouched
mode=$(docker exec "${CUR}" stat -c %a /data 2>/dev/null || echo "?")
[ "${mode}" = "700" ] || fail "/data has mode ${mode}, expected 700"
echo "OK: /data is mode 700"
check_loopback_status
check_blender_cache_runner
check_broadcasting
docker stop -t 20 "${CUR}" >/dev/null || fail "docker stop failed"
rc=$(state_of '{{.State.ExitCode}}')
[ "${rc}" = "0" ] || fail "exit code ${rc} after docker stop, expected 0"
echo "OK: docker stop -> exit code 0"

# --- B. recreate on the same volumes ------------------------------------
echo "== B: new container on the same volumes"
docker rm -v "${CUR}" >/dev/null || fail "docker rm failed"
start_container b 8080 "${FAST_HEALTH[@]}"
wait_healthy
[ "$(served_fingerprint)" = "${fingerprint}" ] || fail "cert fingerprint changed in the new container"
echo "OK: same cert fingerprint after recreate"
check_ffmpeg_from_image
check_stand_in_untouched
docker exec "${CUR}" sh -c 'test -s /data/db.sqlite3 && test -s /data/tls/key.pem && ls /data/logs/*.log >/dev/null' \
    || fail "state files missing from /data after recreate"
echo "OK: database, key and logs in /data"
check_loopback_status
killed=$(docker exec "${CUR}" python -c '
import os, signal
for pid in filter(str.isdigit, os.listdir("/proc")):
    try:
        argv = open(f"/proc/{pid}/cmdline", "rb").read().split(b"\0")
    except OSError:
        continue
    if argv[1:2] == [b"/app/manager/run_manager.py"]:
        os.kill(int(pid), signal.SIGKILL)
        print(pid)
') || true
[ -n "${killed}" ] || fail "no run_manager.py process found in the container"
wait_for_exit "container still running ${EXIT_WAIT_S}s after the manager (pid ${killed}) was killed"
rc=$(state_of '{{.State.ExitCode}}')
[ "${rc}" = "137" ] || fail "exit code ${rc} after the manager was killed, expected 137"
echo "OK: manager killed -> container exited with code 137"
docker rm -v "${CUR}" >/dev/null || fail "docker rm failed"

# --- C. another port, and the FFmpeg download ---------------------------
echo "== C: SETHLANS_MANAGER_PORT=9443, without the image's FFmpeg"
start_container c 9443 -e SETHLANS_MANAGER_PORT=9443 -e SETHLANS_MANAGER_INSTALLED_FFMPEG_DIR= "${FAST_HEALTH[@]}"
wait_healthy
check_https
check_ffmpeg_source bundled "${FFMPEG_DOWNLOAD_WAIT_S}"
check_stand_in_replaced
check_download_reused
docker rm -fv "${CUR}" >/dev/null || fail "docker rm failed"

# --- D. root-owned bind mount -------------------------------------------
echo "== D: /data bind-mounted from a root-owned host folder"
HOST_DIR=$(mktemp -d)
# Same state Docker leaves a missing bind-mount folder in: root, 0755.
docker run --rm --user 0:0 --entrypoint sh -v "${HOST_DIR}:/x" "${IMAGE}" \
    -c 'chown 0:0 /x && chmod 0755 /x' || fail "could not make ${HOST_DIR} root-owned"
CUR="${PREFIX}-d"
set +e
timeout 60 docker run --name "${CUR}" -e SETHLANS_SECURITY_SECRET_KEY \
    -v "${HOST_DIR}:/data" "${IMAGE}" >/dev/null 2>&1
rc=$?
set -e
logs=$(docker logs "${CUR}" 2>&1 || true)
[ "${rc}" = "3" ] || fail "exit code ${rc} with a root-owned /data, expected 3"
grep -q "sudo chown -R 1000:1000" <<< "${logs}" || fail "no chown fix in the message"
if grep -q "Traceback" <<< "${logs}"; then
    fail "traceback printed for a root-owned /data"
fi
echo "OK: root-owned /data -> exit 3 with: $(grep -m 1 'chown' <<< "${logs}")"
docker rm -fv "${CUR}" >/dev/null || fail "docker rm failed"
remove_host_dir

# --- E. no admin --------------------------------------------------------
echo "== E: new data volume, no SETHLANS_ADMIN_* (FR-DK-4)"
docker volume create "${NOADMIN_VOLUME}" >/dev/null
CUR="${PREFIX}-e"
set +e
timeout 120 docker run --name "${CUR}" -e SETHLANS_SECURITY_SECRET_KEY \
    -v "${NOADMIN_VOLUME}:/data" "${IMAGE}" >/dev/null 2>&1
rc=$?
set -e
logs=$(docker logs "${CUR}" 2>&1 || true)
[ "${rc}" = "12" ] || fail "exit code ${rc} with no admin account, expected 12"
grep -q "First start failed: there is no admin account" <<< "${logs}" \
    || fail "no 'no admin account' reason in the logs"
if grep -q "Traceback" <<< "${logs}"; then
    fail "traceback printed for a missing admin account"
fi
echo "OK: no admin -> exit 12 with: $(grep -m 1 'First start failed' <<< "${logs}")"
docker rm -fv "${CUR}" >/dev/null || fail "docker rm failed"
CUR=""
# The README fallback on the same volume (migrated by the start above),
# with the entrypoint cleared as `docker compose run --entrypoint ""` does.
DJANGO_SUPERUSER_PASSWORD="${ADMIN_PASSWORD}"
export DJANGO_SUPERUSER_PASSWORD
out=$(docker run --rm --entrypoint "" -e SETHLANS_SECURITY_SECRET_KEY -e DJANGO_SUPERUSER_PASSWORD \
    -v "${NOADMIN_VOLUME}:/data" "${IMAGE}" \
    python manage.py createsuperuser --noinput --username smoke-cli --email "" 2>&1) \
    || fail "python manage.py createsuperuser failed: ${out}"
echo "OK: python manage.py createsuperuser works with the entrypoint cleared"

# --- F. MariaDB through PyMySQL -----------------------------------------
echo "== F: first start against ${DB_IMAGE} through PyMySQL"
CUR="${DB_CTR}"
wait_healthy
EXTRA_LOG_CTR="${DB_CTR}"
docker volume create "${F_DATA_VOLUME}" >/dev/null
# The stand-in on PATH must not win over the image's own FFmpeg (#852).
# The image's SETHLANS_DB_NAME default is the SQLite path, so the name
# is always given. TLS off, said outright: the running manager's
# [database] tls default is already false (db_tls.py), and this MariaDB
# has no certificate the manager could verify (PyMySQL needs a CA file
# for MySQL TLS).
DB_ARGS=(-e SETHLANS_DB_ENGINE=mysql -e SETHLANS_DB_HOST="${DB_HOST}" -e SETHLANS_DB_PORT=3306
         -e SETHLANS_DB_NAME="${DB_NAME}" -e SETHLANS_DB_USER="${DB_USER}"
         -e SETHLANS_DB_PASSWORD_FILE="${DB_SECRET_IN}" -e SETHLANS_DB_TLS=false
         -v "${SECRET_DIR}/db_password:${DB_SECRET_IN}:ro"
         -v "${SECRET_DIR}/path_ffmpeg:/usr/local/bin/ffmpeg:ro")
VOLUME_ARGS=(-v "${F_DATA_VOLUME}:/data")
start_container f 8080 --network "${NETWORK}" "${DB_ARGS[@]}" "${FAST_HEALTH[@]}"
wait_healthy
check_https
check_admin_login
logs=$(docker logs "${CUR}" 2>&1 || true)
grep -q "Created the admin account '${ADMIN_USER}' from SETHLANS_ADMIN_USERNAME" <<< "${logs}" \
    || fail "no admin account created on MariaDB from SETHLANS_ADMIN_USERNAME + SETHLANS_ADMIN_PASSWORD_FILE"
if grep -qF -e "${ADMIN_PASSWORD}" -e "${DB_PASSWORD}" <<< "${logs}"; then
    fail "a password appears in the logs"
fi
check_ffmpeg_from_image
docker exec "${CUR}" test ! -e /data/db.sqlite3 || fail "the manager made /data/db.sqlite3 instead of using MariaDB"
# Ask MariaDB itself, over TCP as the manager's account (MYSQL_PWD
# passed by name, so the password stays off the command line).
MYSQL_PWD="${DB_PASSWORD}"
export MYSQL_PWD
users=$(docker exec -e MYSQL_PWD "${DB_CTR}" mariadb --host=127.0.0.1 --protocol=tcp --user="${DB_USER}" \
    --batch --skip-column-names --execute "SELECT username FROM auth_user" "${DB_NAME}" 2>&1) \
    || fail "could not read auth_user from MariaDB: ${users}"
grep -qx "${ADMIN_USER}" <<< "${users}" || fail "admin '${ADMIN_USER}' is not in MariaDB's auth_user: ${users}"
echo "OK: manager runs on MariaDB (admin row in ${DB_NAME}.auth_user, no SQLite file in /data)"
docker rm -fv "${CUR}" "${DB_CTR}" >/dev/null || fail "docker rm failed"
CUR=""
EXTRA_LOG_CTR=""

# --- G. no network ------------------------------------------------------
echo "== G: --network none, new data volume (#852)"
docker volume create "${G_DATA_VOLUME}" >/dev/null
CUR="${PREFIX}-g"
# The checks come from this checkout's tools/; the image has none.
docker run -d --name "${CUR}" --network none -e SETHLANS_SECURITY_SECRET_KEY "${ADMIN_ARGS[@]}" \
    -v "${G_DATA_VOLUME}:/data" -v "${TOOLS_DIR}:/app/tools:ro" "${FAST_HEALTH[@]}" "${IMAGE}" >/dev/null \
    || fail "docker run --network none failed"
wait_healthy
docker exec "${CUR}" python -c '
import socket, sys
try:
    socket.create_connection(("1.1.1.1", 443), timeout=5).close()
except OSError as exc:
    print(f"OK: no way out of the container: {exc}")
else:
    sys.exit("the container reached the outside: this check is not offline")
' || fail "step G has a network"
docker exec "${CUR}" python /app/tools/ci/install_check_ffmpeg.py --url https://127.0.0.1:8080 \
    --username "${ADMIN_USER}" --password-file "${ADMIN_SECRET_IN}" \
    --program "${IMAGE_FFMPEG}" --manager-data /data \
    || fail "the FFmpeg or phone code check without a network failed (see above)"
echo "OK: without a network the image's own FFmpeg makes every video preset"
docker rm -fv "${CUR}" >/dev/null || fail "docker rm failed"
CUR=""

echo
echo "PASS: manager boot smoke"
