#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Shared paths and helpers of the Linux real-install CI checks, sourced by
# tools/ci/install_check_linux_{install,run,uninstall}.sh, which
# build-installers.yml runs one after the other on a GitHub-hosted ubuntu
# runner as the runner account (passwordless sudo). They install the real
# .run into /opt/sethlans and use the account's own ~/.local/share/sethlans,
# so they are for throwaway CI machines only, never a workstation.
#
# Everything the three scripts share lives under $RUNNER_TEMP/sethlans-install-ci.
# Every failed check exits 1 with "INSTALL CHECK FAILED:" and the reason.

set -euo pipefail

# Throwaway GitHub-hosted runners only: self-hosted runners (real machines) set RUNNER_TEMP too.
if [ "${RUNNER_ENVIRONMENT:-}" != "github-hosted" ]; then
    echo "INSTALL CHECK FAILED: RUNNER_ENVIRONMENT is '${RUNNER_ENVIRONMENT:-}', not 'github-hosted'." \
        "These checks install into /opt, use sudo and remove Sethlans data, so they run only on" \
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
PREFIX="/opt/sethlans"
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
