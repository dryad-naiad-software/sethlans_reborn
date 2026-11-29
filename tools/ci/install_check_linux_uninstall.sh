#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Real-install CI check, part 3 of 3 (Linux): uninstall with data removal
# (FR-IN-5). CI runners only (see install_check_linux_common.sh), after part 2.
#
#   1. A foreign file goes into the data folder.
#   2. sudo <prefix>/uninstall.sh --remove-data --user=<runner> exits 0 and
#      reports the data removal finished (a foreign file that stays is not a
#      failure).
#   3. The foreign file and its folder stay; the data folder's manager/ and
#      worker/ and the account's settings folder are gone; the install
#      folder, the sethlans link and the desktop entry are gone.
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
pass "program removal: ${PREFIX}, ${SYMLINK_PATH} and the desktop entry are gone"
echo "Install check part 3 passed."
