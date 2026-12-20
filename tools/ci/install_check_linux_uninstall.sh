#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Real-install CI check, part 3 of 3 (Linux): uninstall with data removal
# (FR-IN-5). CI runners only (see install_check_linux_common.sh), after part 2.
#
#   1. A foreign file goes into the data folder, and the account's login profile
#      sets SETHLANS_LOGIN_START=skip, so the launcher's data removal leaves the
#      autostart file and uninstall.sh's own removal is what is tested.
#   2. sudo <prefix>/uninstall.sh --remove-data --user=<runner> exits 0 and
#      reports the data removal finished (a foreign file that stays is not a
#      failure).
#   3. The foreign file and its folder stay; the data folder's manager/ and
#      worker/ and the account's settings folder are gone; the install
#      folder, the sethlans link, the desktop entry and the account's
#      autostart file (FR-AL-7) are gone.
#
# Usage: bash tools/ci/install_check_linux_uninstall.sh

# shellcheck source=install_check_linux_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_check_linux_common.sh"
load_prefix

FOREIGN_FILE="${DATA_DIR}/not-sethlans.txt"
UNINSTALL_LOG="${WORK}/uninstall-output.log"

for path in "${DATA_DIR}/manager" "${DATA_DIR}/worker" "${SETTINGS_INI}"; do
    [ -e "${path}" ] || fail "${path} is missing before the uninstall; nothing to check the removal against"
done
# Root-owned (0700 under makeself's umask), so checked as root.
require_root_path -x "${PREFIX}/uninstall.sh" "${PREFIX}/uninstall.sh is missing before the uninstall"
echo "A file Sethlans did not make; the uninstall must keep it." > "${FOREIGN_FILE}"

# uninstall.sh runs the launcher through `runuser -l`, which drops the caller's environment, so
# SETHLANS_LOGIN_START=skip can only reach it from the account's own login profile. With it there
# the launcher's data removal leaves the autostart file, and the removal tested is uninstall.sh's own (FR-AL-7).
# The profile line is taken out again when the script ends.
PROFILE_FILE="$(sudo runuser -l "${TARGET_USER}" -c 'for f in .bash_profile .bash_login .profile; do [ -e "${HOME}/${f}" ] && { printf %s "${HOME}/${f}"; exit 0; }; done; printf %s "${HOME}/.profile"' </dev/null)"
PROFILE_BACKUP="${WORK}/login-profile.backup"
if [ -e "${PROFILE_FILE}" ]; then cp -p -- "${PROFILE_FILE}" "${PROFILE_BACKUP}"; fi
restore_profile() {
    if [ -e "${PROFILE_BACKUP}" ]; then cp -p -- "${PROFILE_BACKUP}" "${PROFILE_FILE}"; else rm -f -- "${PROFILE_FILE}"; fi
}
trap restore_profile EXIT
printf '
export SETHLANS_LOGIN_START=skip
' >> "${PROFILE_FILE}"
[ "$(sudo runuser -l "${TARGET_USER}" -c 'printf %s "${SETHLANS_LOGIN_START:-}"' </dev/null)" = "skip" ]     || fail "SETHLANS_LOGIN_START=skip in ${PROFILE_FILE} does not reach ${TARGET_USER}'s login shell"
[ -f "${AUTOSTART_FILE}" ] || fail "${AUTOSTART_FILE} is missing before the uninstall; nothing to check its removal against"

code=0
sudo "${PREFIX}/uninstall.sh" --remove-data "--user=${TARGET_USER}" </dev/null 2>&1 | tee "${UNINSTALL_LOG}" || code=$?
[ "${code}" -eq 0 ] || fail "uninstall.sh --remove-data exited ${code}, expected 0"
grep -qF "Data removal for ${TARGET_USER} finished" "${UNINSTALL_LOG}" \
    || fail "uninstall.sh did not report the data removal of ${TARGET_USER} as finished"

[ -f "${FOREIGN_FILE}" ] || fail "the uninstall removed the foreign file ${FOREIGN_FILE}"
for path in "${DATA_DIR}/manager" "${DATA_DIR}/worker"; do
    [ ! -e "${path}" ] || fail "the uninstall left ${path}"
done
if [ -e "${SETTINGS_DIR}" ]; then
    find "${SETTINGS_DIR}" -maxdepth 3 | head -n 40
    fail "the uninstall left the settings folder ${SETTINGS_DIR}"
fi
pass "data removal: Sethlans data and settings gone, the foreign file kept"

for path in "${PREFIX}" "${SYMLINK_PATH}" "${DESKTOP_FILE}"; do
    require_root_gone "${path}"
done
[ ! -e "${AUTOSTART_FILE}" ] && [ ! -L "${AUTOSTART_FILE}" ] || fail "FR-AL-7: the uninstall left the start-at-login file ${AUTOSTART_FILE}"
pass "program removal: ${PREFIX}, ${SYMLINK_PATH} and the desktop entry and the start-at-login file are gone"
echo "Install check part 3 passed."
