#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Shared paths and helpers of the Linux real-install CI checks, sourced by
# tools/ci/install_check_linux_{install,tray,run,uninstall}.sh, which
# build-installers.yml runs one after the other on a GitHub-hosted ubuntu
# runner as the runner account (passwordless sudo). They install the real
# .run into a root-only folder (/opt/sethlans when it qualifies) and use the
# account's own ~/.local/share/sethlans,
# so they are for throwaway CI machines only, never a workstation.
#
# Everything these scripts share lives under $RUNNER_TEMP/sethlans-install-ci.
# Every failed check exits 1 with "INSTALL CHECK FAILED:" and the reason.

set -euo pipefail

# Throwaway GitHub-hosted runners only: self-hosted runners (real machines) set RUNNER_TEMP too.
if [ "${RUNNER_ENVIRONMENT:-}" != "github-hosted" ]; then
    echo "INSTALL CHECK FAILED: RUNNER_ENVIRONMENT is '${RUNNER_ENVIRONMENT:-}', not 'github-hosted'." \
        "These checks install into a system folder, use sudo and remove Sethlans data, so they run only on" \
        "GitHub-hosted runners. Nothing was changed." >&2
    exit 1
fi
if [ -z "${RUNNER_TEMP:-}" ]; then
    echo "INSTALL CHECK FAILED: RUNNER_TEMP is not set; these checks run only on CI runners." >&2
    exit 1
fi

CI_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${CI_DIR}/../.." && pwd)"
FILES_HELPER="${CI_DIR}/install_check_files.py"

WORK="${RUNNER_TEMP}/sethlans-install-ci"
ANSWERS_DIR="${WORK}/answers"
DATA_DIR="${WORK}/data"
GOOD_ANSWERS="${ANSWERS_DIR}/manager_worker.ini"
GROUP_WRITABLE_ANSWERS="${ANSWERS_DIR}/group_writable.ini"
ADMIN_PASSWORD_FILE="${ANSWERS_DIR}/admin_password"
WORKER_PASSWORD_FILE="${ANSWERS_DIR}/worker_password"
HASHES_FILE="${WORK}/answers-sha256.txt"

ADMIN_USER="ci-admin"
MANAGER_PORT=8080
BASE_URL="https://127.0.0.1:${MANAGER_PORT}"

TARGET_USER="$(id -un)"
# The install folder: the default /opt/sethlans when /opt qualifies, else the
# first of the others whose whole chain is root-only (install.sh's rule).
# Part 1 picks it (choose_prefix) and records it; parts 2 and 3 read it (load_prefix).
DEFAULT_PREFIX="/opt/sethlans"
PREFIX_CANDIDATES="${DEFAULT_PREFIX} /srv/sethlans /usr/local/sethlans /usr/lib/sethlans /var/opt/sethlans"
PREFIX_FILE="${WORK}/prefix"
PREFIX=""
SYMLINK_PATH="/usr/local/bin/sethlans"
DESKTOP_FILE="/usr/share/applications/sethlans.desktop"

# No SETHLANS_* variable may steer the installer, launcher or uninstaller.
while IFS= read -r name; do
    unset "${name}"
done < <(compgen -e | grep '^SETHLANS_' || true)

# install.sh sets up through `runuser -l`, so the account's login environment
# decides the settings folder ($XDG_DATA_HOME/sethlans, else ~/.local/share/sethlans).
LOGIN_DATA_HOME="$(sudo runuser -l "${TARGET_USER}" -c 'printf %s "${XDG_DATA_HOME:-${HOME}/.local/share}"' </dev/null)"
SETTINGS_DIR="${LOGIN_DATA_HOME}/sethlans"
SETTINGS_INI="${SETTINGS_DIR}/sethlans.ini"
SETUP_LOG="${SETTINGS_DIR}/logs/unattended-setup.log"
# The start-at-login entry (FR-AL-4): ${XDG_CONFIG_HOME:-~/.config}/autostart/sethlans.desktop in the same login environment.
LOGIN_CONFIG_HOME="$(sudo runuser -l "${TARGET_USER}" -c 'printf %s "${XDG_CONFIG_HOME:-${HOME}/.config}"' </dev/null)"
AUTOSTART_FILE="${LOGIN_CONFIG_HOME}/autostart/sethlans.desktop"

fail() {
    echo "::error::$*"
    echo "INSTALL CHECK FAILED: $*" >&2
    exit 1
}

pass() {
    echo "PASS: $*"
}

# The setup mode when sethlans.ini is finished (shared.settings_file.setup_finished), else nothing.
setup_finished() {
    [ -f "$1" ] || return 0
    python "${FILES_HELPER}" finished "$1" 2>/dev/null || true
}

# Print the Sethlans logs of the account (they never hold a secret), for a failed check.
show_logs() {
    local folder log
    for folder in "${SETTINGS_DIR}/logs" "${DATA_DIR}/manager/logs" "${DATA_DIR}/worker/logs"; do
        [ -d "${folder}" ] || continue
        for log in "${folder}"/*.log; do
            [ -f "${log}" ] || continue
            echo "--- ${log} (last 150 lines) ---"
            tail -n 150 -- "${log}" || true
        done
    done
}

# The PIDs whose executable is under the install folder's bin/.
installed_pids() {
    local entry exe
    for entry in /proc/[0-9]*; do
        exe="$(readlink -- "${entry}/exe" 2>/dev/null)" || continue
        case "${exe}" in
            "${PREFIX}/bin/"*) printf '%s\n' "${entry##*/}" ;;
        esac
    done
}

# show_chain <path>: owner, group and mode of the path's nearest existing level and every parent up to /.
show_chain() {
    local path="$1"
    while [ ! -e "${path}" ] && [ "${path}" != "/" ]; do
        path="${path%/*}"
        path="${path:-/}"
    done
    while :; do
        stat -c '%A %U:%G %n' -- "${path}" || true
        [ "${path}" = "/" ] && return 0
        path="${path%/*}"
        path="${path:-/}"
    done
}

# root_only_chain <path>: true when its nearest existing level and every parent up to /
# are owned by root and not group- or other-writable (install.sh's rule, checked independently).
root_only_chain() {
    local path="$1" info
    while [ ! -e "${path}" ] && [ "${path}" != "/" ]; do
        path="${path%/*}"
        path="${path:-/}"
    done
    while :; do
        info="$(stat -c '%u %a' -- "${path}" 2>/dev/null)" || return 1
        [ "${info%% *}" = "0" ] || return 1
        [ $((8#${info#* } & 8#022)) -eq 0 ] || return 1
        [ "${path}" = "/" ] && return 0
        path="${path%/*}"
        path="${path:-/}"
    done
}

# Part 1: the first candidate that does not exist yet and whose chain is root-only; recorded in PREFIX_FILE.
choose_prefix() {
    local candidate
    for candidate in ${PREFIX_CANDIDATES}; do
        echo "--- ${candidate} ---"
        show_chain "${candidate}"
        if [ -z "${PREFIX}" ] && [ ! -e "${candidate}" ] && root_only_chain "${candidate}"; then
            PREFIX="${candidate}"
        fi
    done
    [ -n "${PREFIX}" ] || fail "none of ${PREFIX_CANDIDATES} is new with a root-only chain on this runner"
    printf '%s\n' "${PREFIX}" > "${PREFIX_FILE}"
    echo "Install folder for the checks: ${PREFIX}"
}

# Parts 2 and 3: the install folder part 1 chose.
load_prefix() {
    [ -f "${PREFIX_FILE}" ] || fail "no install folder recorded in ${PREFIX_FILE}; part 1 did not run"
    PREFIX="$(cat -- "${PREFIX_FILE}")"
    [ -n "${PREFIX}" ] || fail "the install folder recorded in ${PREFIX_FILE} is empty"
    case " ${PREFIX_CANDIDATES} " in
        *" ${PREFIX} "*) ;;
        *) fail "the recorded install folder '${PREFIX}' is not one of ${PREFIX_CANDIDATES}" ;;
    esac
}

# Root-owned install items are checked as root: under makeself (umask 077) a file
# install.sh copies and only `chmod +x`es, such as uninstall.sh, is 0700 root, so
# a test as the runner account would miss it. A test as the runner could also
# miss a path below a folder it cannot search and so pass "gone" checks vacuously.
root_stat() {
    local path
    for path in "$@"; do
        sudo stat -c '%A %U:%G %n' -- "${path}" 2>&1 || true
    done
}

# require_root_path <test flag> <path> <failure message>: `sudo test <flag> <path>` must hold.
require_root_path() {
    if ! sudo test "$1" "$2"; then
        root_stat "$2" "$(dirname -- "$2")"
        fail "$3"
    fi
}

# require_root_gone <path>: neither the path nor a link of that name is there, seen as root.
require_root_gone() {
    if sudo test -e "$1" || sudo test -L "$1"; then
        root_stat "$1"
        fail "the uninstall left $1"
    fi
}
