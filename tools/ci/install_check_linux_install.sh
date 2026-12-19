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
#   2. The install folder: /opt/sethlans when /opt's chain is root-only,
#      else the first candidate whose chain is (choose_prefix; every level
#      is printed). When the default does not qualify, the .run must refuse
#      it with install.sh's root-only message.
#   3. AC-11: sudo ./x.run -- --prefix=<it> --setup-file=<the 0660 copy>
#      --user=<runner> gets past the install folder check, exits 1 and
#      setup is not finished.
#   4. The same with the good file exits 0;
#      the answers files are unchanged, unattended-setup.log reports the
#      save and sethlans.ini is finished as manager_worker; the runner's
#      autostart file points TryExec= at the installed launcher (FR-AL-4).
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
start_at_login = true
EOF
}

prepare_answers() {
    local path
    for path in "${SETTINGS_DIR}" "${WORK}"; do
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

INSTALL_LOG="${WORK}/installer-output.log"

run_installer() {
    # run_installer <.run options...>: the .run's exit code on stdout; its output in
    # the job log and in INSTALL_LOG.
    local code=0
    sudo "${RUN_FILE}" -- "$@" </dev/null 2>&1 | tee "${INSTALL_LOG}" >&2 || code=$?
    echo "${code}"
}

run_setup_install() {
    # run_setup_install <answers file>: run_installer into PREFIX with that file.
    run_installer "--prefix=${PREFIX}" "--setup-file=$1" "--user=${TARGET_USER}"
}

assert_files_installed() {
    # The .run got past its install folder and root checks and copied the files,
    # so a later failure is the setup's, not an early refusal.
    if grep -qF 'Cannot install to' "${INSTALL_LOG}" || ! grep -qF -- "--- Installing Sethlans to ${PREFIX} ---" "${INSTALL_LOG}"; then
        fail "the .run stopped before installing into ${PREFIX} ($1); see its output above"
    fi
}

# When /opt does not qualify, the default /opt/sethlans must be refused with
# install.sh's root-only message (a refusal before root or setup checks: nothing is installed).
check_default_prefix_refused() {
    local code
    if [ "${PREFIX}" = "${DEFAULT_PREFIX}" ]; then
        pass "the default ${DEFAULT_PREFIX} qualifies on this runner"
        return 0
    fi
    if root_only_chain "${DEFAULT_PREFIX}"; then
        echo "${DEFAULT_PREFIX} exists already; its refusal is not checked"
        return 0
    fi
    code="$(run_installer)"
    [ "${code}" -eq 1 ] || fail "the .run into the default ${DEFAULT_PREFIX} (not root-only here) exited ${code}, expected 1"
    grep -qF "Cannot install to ${DEFAULT_PREFIX}: Sethlans installs only into a folder that root owns" "${INSTALL_LOG}" \
        || fail "the .run did not give the root-only refusal for ${DEFAULT_PREFIX}"
    if sudo test -e "${DEFAULT_PREFIX}"; then
        root_stat "${DEFAULT_PREFIX}"
        fail "the refused install made ${DEFAULT_PREFIX}"
    fi
    pass "the default ${DEFAULT_PREFIX} is refused here (its chain is not root-only), nothing installed"
}

check_group_writable_refused() {
    local code mode
    code="$(run_setup_install "${GROUP_WRITABLE_ANSWERS}")"
    assert_files_installed "group-writable answers file, exit ${code}"
    [ "${code}" -eq 1 ] || { show_logs; fail "the .run with a group-writable answers file exited ${code}, expected 1 (AC-11)"; }
    mode="$(setup_finished "${SETTINGS_INI}")"
    [ -z "${mode}" ] || fail "a group-writable answers file finished setup (mode ${mode})"
    # shared/answers_trust/rules.py's refusal of a file others can change or read, then the summary line.
    grep -qE 'can be (changed|read) by other accounts \(mode 0660\)' "${SETUP_LOG}" 2>/dev/null \
        || { show_logs; fail "${SETUP_LOG} does not report the group-writable answers file (mode 0660)"; }
    grep -qF 'not saved' "${SETUP_LOG}" 2>/dev/null || { show_logs; fail "${SETUP_LOG} does not report the refused setup"; }
    pass "AC-11: the group-writable answers file is refused (exit 1), setup not finished"
}

require_mode() {
    # require_mode <path> <mode>: <path> is <mode> and root:root, checked as root (#382).
    local got
    got="$(sudo stat -c '%a %U:%G' -- "$1" 2>&1)" || got="missing"
    [ "${got}" = "$2 root:root" ] || { root_stat "$1"; fail "#382: ${1} is '${got}', expected '$2 root:root'"; }
}

check_file_modes() {
    require_mode "${PREFIX}/LICENSE.txt" 644
    require_mode "${PREFIX}/version.json" 644
    require_mode "${PREFIX}/uninstall.sh" 755
    test -r "${PREFIX}/LICENSE.txt" || { root_stat "${PREFIX}/LICENSE.txt"; fail "#382: ${TARGET_USER} cannot read ${PREFIX}/LICENSE.txt"; }
    pass "#382: LICENSE.txt and version.json 644, uninstall.sh 755, all root:root; LICENSE.txt readable by ${TARGET_USER}"
}

# FR-AL-2, FR-AL-4: the saved setup (start_at_login = true, no SETHLANS_* variable set) wrote the
# runner account's autostart file, which starts the installed launcher.
check_login_entry() {
    [ -f "${AUTOSTART_FILE}" ] || fail "the install wrote no start-at-login file ${AUTOSTART_FILE} (start at login was on in the answers)"
    grep -qxF "TryExec=${PREFIX}/bin/launcher/run_launcher" "${AUTOSTART_FILE}"         || { cat -- "${AUTOSTART_FILE}"; fail "${AUTOSTART_FILE} has no line TryExec=${PREFIX}/bin/launcher/run_launcher"; }
    grep -qF -- '--no-browser' "${AUTOSTART_FILE}" || { cat -- "${AUTOSTART_FILE}"; fail "${AUTOSTART_FILE} does not start the launcher with --no-browser"; }
    pass "start at login: ${AUTOSTART_FILE} starts ${PREFIX}/bin/launcher/run_launcher --no-browser"
}

check_good_install() {
    local code mode
    code="$(run_setup_install "${GOOD_ANSWERS}")"
    assert_files_installed "good answers file, exit ${code}"
    [ "${code}" -eq 0 ] || { show_logs; fail "the .run with good answers exited ${code}, expected 0"; }
    sha256sum --check --quiet -- "${HASHES_FILE}" || fail "an answers file was changed"
    grep -qF 'saved (mode manager_worker)' "${SETUP_LOG}" || { show_logs; fail "${SETUP_LOG} does not report the save"; }
    mode="$(setup_finished "${SETTINGS_INI}")"
    [ "${mode}" = "manager_worker" ] || fail "sethlans.ini setup is '${mode}', expected finished as manager_worker"
    # Root-owned items, checked as root (see require_root_path). Part 3 checks they are gone.
    require_root_path -x "${PREFIX}/bin/launcher/run_launcher" "${PREFIX}/bin/launcher/run_launcher is missing or not executable"
    require_root_path -L "${SYMLINK_PATH}" "the install made no link ${SYMLINK_PATH}"
    [ "$(sudo readlink -- "${SYMLINK_PATH}")" = "${PREFIX}/sethlans" ] \
        || { root_stat "${SYMLINK_PATH}"; fail "${SYMLINK_PATH} does not point to ${PREFIX}/sethlans"; }
    require_root_path -f "${DESKTOP_FILE}" "the install wrote no ${DESKTOP_FILE}"
    require_root_path -x "${PREFIX}/uninstall.sh" "the install wrote no executable ${PREFIX}/uninstall.sh"
    check_file_modes
    check_login_entry
    pass "good answers: exit 0, the save logged, sethlans.ini finished, answers files unchanged"
}

prepare_answers
choose_prefix
check_default_prefix_refused
check_group_writable_refused
check_good_install
echo "Install check part 1 passed."
