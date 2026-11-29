#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Real-install CI check, part 1 of 3 (Linux): the .run refusal and the
# unattended install (FR-IN-3, AC-11). CI runners only (see
# install_check_linux_common.sh).
#
#   1. Owner-only answers files (FR-UA-3): a good manager_worker one (0600,
#      in a 0700 folder, owned by the runner account), the secrets in 0600
#      *_file files, and a group-writable (0660) copy of the good one.
#   2. AC-11: sudo ./x.run -- --setup-file=<the 0660 copy> --user=<runner>
#      exits 1 and setup is not finished.
#   3. sudo ./x.run -- --setup-file=<the good one> --user=<runner> exits 0;
#      the answers files are unchanged, unattended-setup.log reports the
#      save and sethlans.ini is finished as manager_worker.
#
# Usage: bash tools/ci/install_check_linux_install.sh <path to the .run>

# shellcheck source=install_check_linux_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_check_linux_common.sh"

[ $# -eq 1 ] || fail "usage: $0 <path to the .run>"
RUN_FILE="$(realpath -- "$1")"
[ -f "${RUN_FILE}" ] || fail "no installer at ${RUN_FILE}"
chmod +x "${RUN_FILE}"

secret() {
    printf 'Ci-%s' "$(openssl rand -base64 24)"
}

owner_only_file() {
    python "${FILES_HELPER}" file "$1" || fail "could not write the owner-only file $1"
}

answers_text() {
    cat <<EOF
[setup]
mode = manager_worker

[paths]
data_dir = ${DATA_DIR}

[server]
host = 0.0.0.0
port = ${MANAGER_PORT}

[database]
engine = sqlite

[admin]
username = ${ADMIN_USER}
email = ${ADMIN_USER}@example.com
password_file = ${ADMIN_PASSWORD_FILE}

[worker]
compute = cpu
cards = none
ui_password_file = ${WORKER_PASSWORD_FILE}

[launcher]
start_at_login = false
EOF
}

prepare_answers() {
    local path
    for path in "${PREFIX}" "${SETTINGS_DIR}" "${WORK}"; do
        [ ! -e "${path}" ] || fail "${path} already exists; the check needs a fresh runner"
    done
    python "${FILES_HELPER}" dir "${WORK}" || fail "could not make ${WORK}"
    python "${FILES_HELPER}" dir "${ANSWERS_DIR}" || fail "could not make ${ANSWERS_DIR}"
    secret | owner_only_file "${ADMIN_PASSWORD_FILE}"
    secret | owner_only_file "${WORKER_PASSWORD_FILE}"
    answers_text | owner_only_file "${GOOD_ANSWERS}"
    answers_text | owner_only_file "${GROUP_WRITABLE_ANSWERS}"
    chmod 0660 "${GROUP_WRITABLE_ANSWERS}"
    sha256sum -- "${GOOD_ANSWERS}" "${GROUP_WRITABLE_ANSWERS}" > "${HASHES_FILE}"
    pass "answers files in ${ANSWERS_DIR} (one of them group-writable)"
}

run_installer() {
    # run_installer <answers file>: the .run's exit code on stdout; its output in the log.
    local code=0
    sudo "${RUN_FILE}" -- "--setup-file=$1" "--user=${TARGET_USER}" </dev/null >&2 || code=$?
    echo "${code}"
}

check_group_writable_refused() {
    local code mode
    code="$(run_installer "${GROUP_WRITABLE_ANSWERS}")"
    [ "${code}" -eq 1 ] || { show_logs; fail "the .run with a group-writable answers file exited ${code}, expected 1 (AC-11)"; }
    mode="$(setup_finished "${SETTINGS_INI}")"
    [ -z "${mode}" ] || fail "a group-writable answers file finished setup (mode ${mode})"
    # shared/answers_trust/rules.py's refusal of a file others can change or read, then the summary line.
    grep -qE 'can be (changed|read) by other accounts \(mode 0660\)' "${SETUP_LOG}" 2>/dev/null \
        || { show_logs; fail "${SETUP_LOG} does not report the group-writable answers file (mode 0660)"; }
    grep -qF 'not saved' "${SETUP_LOG}" 2>/dev/null || { show_logs; fail "${SETUP_LOG} does not report the refused setup"; }
    pass "AC-11: the group-writable answers file is refused (exit 1), setup not finished"
}

check_good_install() {
    local code mode
    code="$(run_installer "${GOOD_ANSWERS}")"
    [ "${code}" -eq 0 ] || { show_logs; fail "the .run with good answers exited ${code}, expected 0"; }
    sha256sum --check --quiet -- "${HASHES_FILE}" || fail "an answers file was changed"
    grep -qF 'saved (mode manager_worker)' "${SETUP_LOG}" || { show_logs; fail "${SETUP_LOG} does not report the save"; }
    mode="$(setup_finished "${SETTINGS_INI}")"
    [ "${mode}" = "manager_worker" ] || fail "sethlans.ini setup is '${mode}', expected finished as manager_worker"
    [ -x "${PREFIX}/bin/launcher/run_launcher" ] || fail "${PREFIX}/bin/launcher/run_launcher is missing"
    # Part 3 checks these are gone; make sure they were there.
    [ -L "${SYMLINK_PATH}" ] && [ "$(readlink -- "${SYMLINK_PATH}")" = "${PREFIX}/sethlans" ] \
        || fail "${SYMLINK_PATH} does not point to ${PREFIX}/sethlans"
    [ -f "${DESKTOP_FILE}" ] || fail "the install wrote no ${DESKTOP_FILE}"
    [ -x "${PREFIX}/uninstall.sh" ] || fail "the install wrote no ${PREFIX}/uninstall.sh"
    pass "good answers: exit 0, the save logged, sethlans.ini finished, answers files unchanged"
}

prepare_answers
check_group_writable_refused
check_good_install
echo "Install check part 1 passed."
