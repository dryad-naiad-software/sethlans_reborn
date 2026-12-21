#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Real-install CI check, part 2 of 3 (Linux): the installed launcher runs
# headless. CI runners only (see install_check_linux_common.sh),
# after part 1.
#
#   1. Starts the installed `<prefix>/sethlans --no-browser` as the runner account,
#      with no DISPLAY or WAYLAND_DISPLAY, so the no-tray path runs; its log
#      must say so.
#   2. Waits for https://127.0.0.1:8080/api/health/ through the manager's
#      Caddy (self-signed: certificate checks are skipped for these loopback
#      probes only).
#   3. The admin from the answers file logs in (POST /api/auth/login/); a
#      wrong password is refused with 401.
#   4. Stops the launcher with a stop signal to its PID and checks that
#      nothing runs from the install folder any more.
#
# Usage: bash tools/ci/install_check_linux_run.sh

# shellcheck source=install_check_linux_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_check_linux_common.sh"
load_prefix

READY_SECONDS=240
STOP_SECONDS=30
LAUNCHER_LOG="${WORK}/launcher-output.log"
NO_TRAY_LINE="No display: Sethlans runs without a tray"
LAUNCHER_PID=""

show_launcher_output() {
    echo "--- launcher output (last 100 lines) ---"
    tail -n 100 -- "${LAUNCHER_LOG}" 2>/dev/null || true
    show_logs
}

stop_launcher() {
    [ -n "${LAUNCHER_PID}" ] || return 0
    local waited=0 code=0
    kill -TERM "${LAUNCHER_PID}" 2>/dev/null || true
    while [ "${waited}" -lt "${STOP_SECONDS}" ] && [ -n "$(installed_pids)" ]; do
        sleep 1
        waited=$((waited + 1))
    done
    wait "${LAUNCHER_PID}" 2>/dev/null || code=$?
    LAUNCHER_PID=""
    local left
    left="$(installed_pids)"
    if [ -n "${left}" ]; then
        # shellcheck disable=SC2086 # one PID per word
        ps -o pid,args -p $(echo ${left} | tr ' ' ',') || true
        # shellcheck disable=SC2086
        kill -KILL ${left} 2>/dev/null || true
        fail "processes still run from ${PREFIX}/bin ${STOP_SECONDS} s after the stop signal"
    fi
    pass "the launcher stopped on SIGTERM (exit ${code}); nothing runs from ${PREFIX}/bin"
}

on_exit() {
    local code=$?
    if [ -n "${LAUNCHER_PID}" ]; then
        [ "${code}" -eq 0 ] || show_launcher_output
        stop_launcher
    fi
    exit "${code}"
}
trap on_exit EXIT

health_code() {
    curl -sk -o /dev/null -w '%{http_code}' --max-time 5 "${BASE_URL}/api/health/" 2>/dev/null || true
}

wait_for_health() {
    local waited=0
    while [ "${waited}" -lt "${READY_SECONDS}" ]; do
        [ "$(health_code)" = "200" ] && { pass "${BASE_URL}/api/health/ answers 200"; return 0; }
        kill -0 "${LAUNCHER_PID}" 2>/dev/null || { show_launcher_output; fail "the launcher exited while waiting for the health check"; }
        sleep 2
        waited=$((waited + 2))
    done
    show_launcher_output
    fail "the manager health check was not ready within ${READY_SECONDS} s"
}

login() {
    # login <password>: "<HTTP status> <username in the answer>"; the body goes on stdin, never in argv.
    # The sign in is CSRF-checked: the cookie from GET /api/auth/csrf/ goes back as the X-CSRFToken header.
    local body="${WORK}/login-answer.json" jar="${WORK}/login-cookies" status username token
    rm -f -- "${body}" "${jar}"
    curl -sk -c "${jar}" -o /dev/null --max-time 15 "${BASE_URL}/api/auth/csrf/" || true
    token="$(awk '$6 == "csrftoken" { print $7 }' "${jar}" 2>/dev/null || true)"
    status="$(printf '%s' "$1" \
        | python -c 'import json, sys; print(json.dumps({"username": sys.argv[1], "password": sys.stdin.read()}))' \
            "${ADMIN_USER}" \
        | curl -sk -b "${jar}" -o "${body}" -w '%{http_code}' --max-time 15 -H 'Content-Type: application/json' \
            -H "X-CSRFToken: ${token}" -H "Origin: ${BASE_URL}" -H "Referer: ${BASE_URL}/" \
            --data-binary @- "${BASE_URL}/api/auth/login/" || true)"
    username="$(python -c 'import json, sys; print(json.load(open(sys.argv[1])).get("username", ""))' \
        "${body}" 2>/dev/null || true)"
    printf '%s %s\n' "${status}" "${username}"
}

check_login() {
    local password answer
    password="$(cat -- "${ADMIN_PASSWORD_FILE}")"
    answer="$(login "${password}")"
    [ "${answer}" = "200 ${ADMIN_USER}" ] || fail "the admin login answered '${answer}', expected 200 with username ${ADMIN_USER}"
    answer="$(login "${password}x")"
    [ "${answer%% *}" = "401" ] || fail "a wrong admin password answered '${answer}', expected 401"
    pass "the admin from the answers file logs in; a wrong password is refused"
}

check_no_tray_line() {
    if grep -qF "${NO_TRAY_LINE}" "${LAUNCHER_LOG}" "${SETTINGS_DIR}"/logs/*.log 2>/dev/null; then
        pass "headless: the launcher runs without a tray and says so"
    else
        show_launcher_output
        fail "the launcher started without a display but logged no '${NO_TRAY_LINE}' line"
    fi
}

[ -z "$(installed_pids)" ] || fail "Sethlans already runs from ${PREFIX}/bin before the check"
echo "Starting ${PREFIX}/sethlans --no-browser as ${TARGET_USER} (no display)"
env -u DISPLAY -u WAYLAND_DISPLAY XDG_DATA_HOME="${LOGIN_DATA_HOME}" \
    "${PREFIX}/sethlans" --no-browser </dev/null >"${LAUNCHER_LOG}" 2>&1 &
LAUNCHER_PID=$!
wait_for_health
check_login
check_no_tray_line
stop_launcher
echo "Install check part 2 passed."
