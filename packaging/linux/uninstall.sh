#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Uninstall script for Sethlans on Linux (FR-IN-5).
# Placed in the install directory (e.g., /opt/sethlans/uninstall.sh)
# by install.sh.
#
# Usage: sudo /opt/sethlans/uninstall.sh [--user=<name>] [--remove-data | --keep-data]
#
# The install folder is the real folder of this script (links resolved). It
# must hold install.sh's marker and bin/launcher/run_launcher; only the
# entries install.sh puts there are removed, then the folder if it is empty.
#
# On a terminal it asks whether to keep or remove the data, before anything is
# stopped or removed (issue #953; the pieces are in common.sh); --keep-data and
# --remove-data answer beforehand. Without a terminal nothing is asked and the
# data is kept unless --remove-data is given. When it goes, the data of one account
# only (--user, else the account that ran sudo) is removed by the launcher
# itself, run as that account before the program files go:
#
#   runuser -l <user> -c 'env -u SETHLANS_SETTINGS_DIR -u SETHLANS_SETTINGS_FILE
#       <install dir>/bin/launcher/run_launcher --remove-data
#       --remove-data-result <new file>'
#
# It removes Sethlans's files and folders, the folders with everything in
# them (a person's own files too), keeps what lies beside them, and prints
# what it left and why. A partial or refused removal is reported but does
# not fail the uninstall; on a terminal one that was refused (Sethlans still
# runs) or could not start stops it, with the program still installed.
#
# The start-at-login entry of the account (--user, else the account that ran
# sudo) is removed too, best effort and always: the check and the removal run
# in that account's own shell, so root never reads the file. It goes only when
# its TryExec= line points into this install folder. Another account's entry
# is inert once the program is gone, because TryExec= no longer exists.

set -euo pipefail
export LC_ALL=C

INSTALL_DIR="$(dirname "$(readlink -f -- "${BASH_SOURCE[0]}")")"

# A copy of common.sh's root_only_chain (a test keeps the bodies the same): the
# folder, and common.sh in it, are checked before anything there is sourced.
early_root_only_chain() {
    # root_only_chain <canonical absolute path>: true when the path (or, while it
    # does not exist yet, its nearest existing parent) and every parent up to /
    # are owned by root (uid 0) and not group- or other-writable.
    local path="$1" info uid mode
    while [ ! -e "${path}" ] && [ "${path}" != "/" ]; do
        path="${path%/*}"
        path="${path:-/}"
    done
    while :; do
        info="$(stat -c '%u %a' -- "${path}" 2>/dev/null)" || return 1
        uid="${info%% *}"
        mode="${info#* }"
        [ "${uid}" = "0" ] || return 1
        case "${mode}" in
            ""|*[!0-7]*) return 1 ;;
        esac
        [ $((8#${mode} & 8#022)) -eq 0 ] || return 1
        [ "${path}" = "/" ] && return 0
        path="${path%/*}"
        path="${path:-/}"
    done
}

if [ ! -f "${INSTALL_DIR}/common.sh" ] || ! early_root_only_chain "${INSTALL_DIR}/common.sh"; then
    echo "[ERROR] Refusing to uninstall from $(printf '%s' "${INSTALL_DIR}" | tr -cd '\040-\176'):" \
        "Sethlans installs only into a folder that root owns and nobody else can write to" \
        "(the default is /opt/sethlans), with its common.sh. Nothing was removed." >&2
    exit 1
fi
# shellcheck source=common.sh
source "${INSTALL_DIR}/common.sh"

REMOVE_DATA=0
KEEP_DATA=0
DATA_FAILED=0
NOT_REMOVED="Nothing was removed."
# How long to wait for stopped Sethlans processes to exit.
STOP_WAIT_SECONDS=10
SYMLINK_PATH="/usr/local/bin/sethlans"
DESKTOP_DIR="/usr/share/applications"
DESKTOP_FILE="${DESKTOP_DIR}/sethlans.desktop"
ICON_THEME_DIR="/usr/share/icons/hicolor"
ICON_FILE="${ICON_THEME_DIR}/512x512/apps/sethlans.png"

usage() {
    echo "Usage: sudo ${INSTALL_DIR}/uninstall.sh [--user=<name>] [--remove-data | --keep-data]"
    echo ""
    echo "Options:"
    echo "  --remove-data    Also remove one account's Sethlans data (settings, manager"
    echo "                   and worker data). Its folders (manager, worker, setup,"
    echo "                   logs) go with everything in them, your own files too;"
    echo "                   only your files beside them are kept"
    echo "  --keep-data      Keep all Sethlans data, without being asked"
    echo "  --user=<name>    The account whose start-at-login entry to remove, and whose"
    echo "                   data this is about (default: the account that ran sudo;"
    echo "                   root only as --user=root)"
    echo ""
    echo "Without --remove-data and --keep-data you are asked on a terminal. Where there"
    echo "is no terminal, all Sethlans data is kept."
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --remove-data)
                REMOVE_DATA=1
                ;;
            --keep-data)
                KEEP_DATA=1
                ;;
            --user=*)
                TARGET_USER="${1#*=}"
                USER_GIVEN=1
                ;;
            --user)
                fail 2 "--user needs a value: --user=<name>"
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            *)
                usage >&2
                fail 2 "Unknown option: $1. ${NOT_REMOVED}"
                ;;
        esac
        shift
    done
    if [ "${REMOVE_DATA}" -eq 1 ] && [ "${KEEP_DATA}" -eq 1 ]; then
        fail 2 "--remove-data and --keep-data cannot be used together. ${NOT_REMOVED}"
    fi
}

require_root() {
    if [ "$(id -u)" -ne 0 ]; then
        echo "[ERROR] Uninstall requires root privileges." >&2
        echo "Run with: sudo ${INSTALL_DIR}/uninstall.sh $*" >&2
        exit 1
    fi
}

check_install_dir() {
    refuse_unprintable "The install folder" "${INSTALL_DIR}"
    if is_system_dir "${INSTALL_DIR}"; then
        fail 1 "Refusing to uninstall from ${INSTALL_DIR}: a system folder. ${NOT_REMOVED}"
    fi
    if [ ! -f "${INSTALL_DIR}/${INSTALL_MARKER}" ] || [ ! -f "${INSTALL_DIR}/bin/launcher/run_launcher" ]; then
        fail 1 "Refusing to uninstall from ${INSTALL_DIR}: it has no ${INSTALL_MARKER} or bin/launcher/run_launcher, so it is not a Sethlans install folder. ${NOT_REMOVED}"
    fi
}

stop_running_from() {
    # stop_running_from <folder>: TERM what runs from it, then wait for it to end.
    local pids waited=0
    pids="$(pids_running_from "$1")"
    [ -n "${pids}" ] || return 0
    # shellcheck disable=SC2086 # one PID per word, digits only
    kill -TERM ${pids} 2>/dev/null || true
    while [ "${waited}" -lt "${STOP_WAIT_SECONDS}" ] && [ -n "$(pids_running_from "$1")" ]; do
        sleep 1
        waited=$((waited + 1))
    done
}

stop_processes() {
    # By executable path, so only this install's programs are stopped. The
    # launcher first (it stops its own children and lets go of its lock,
    # which --remove-data needs), then anything else left.
    stop_running_from "${INSTALL_DIR}/bin/launcher"
    stop_running_from "${INSTALL_DIR}/bin"
    local left
    left="$(pids_running_from "${INSTALL_DIR}/bin")"
    if [ -n "${left}" ]; then
        echo "[WARNING] Sethlans processes still running: $(printf '%s' "${left}" | tr '\n' ' ')" >&2
    fi
}

remove_user_data() {
    echo "--- Removing the Sethlans data of ${TARGET_USER} ---"
    if ! make_result_dir; then
        if on_terminal; then
            fail 1 "No data of ${TARGET_USER} was removed, so the program stays installed too. Put that right and run this again, or use --keep-data to remove only the program."
        fi
        DATA_FAILED=1
        echo "[WARNING] No data was removed; the uninstall goes on." >&2
        return 0
    fi
    local result_file="${RESULT_DIR}/remove-data-result.json"
    # The user's own login environment finds the folders setup used; the two
    # SETHLANS_SETTINGS_* variables are dropped so nothing points it elsewhere.
    local command
    command="$(printf '%q ' env -u SETHLANS_SETTINGS_DIR -u SETHLANS_SETTINGS_FILE \
        "${INSTALL_DIR}/bin/launcher/run_launcher" --remove-data --remove-data-result "${result_file}")"

    # The Linux launcher has a console: its own Removed: and [LEFT] lines show here.
    local code=0 raw
    runuser -l "${TARGET_USER}" -c "${command}" </dev/null 2>&1 | printable || code=$?
    raw="$(read_result "${result_file}")"
    if [ "${code}" -eq 0 ] && result_ok "${raw}"; then
        if [ "${DATA_STATE}" = "none" ]; then
            no_data_notice
            return 0
        fi
        echo "Data removal for ${TARGET_USER} finished. Anything listed as left is not Sethlans's and was kept."
        return 0
    fi
    if on_terminal && { [ "${code}" -eq 2 ] || { [ "${code}" -ne 0 ] && [ -z "${raw}" ]; }; }; then
        # Refused as a whole, or the launcher never ran (the account's login shell does
        # not work), and somebody is there to put it right and try again.
        fail 1 "The data of ${TARGET_USER} was not removed, for the reason above, so the program stays installed too. Put that right and run this again, or use --keep-data to remove only the program."
    fi
    DATA_FAILED=1
    if [ -n "${raw}" ]; then
        echo "[WARNING] Data removal result: $(printf '%s' "${raw}" | printable)" >&2
    else
        echo "[WARNING] The launcher left no data removal result." >&2
    fi
    echo "[WARNING] Data removal for ${TARGET_USER} was not complete (launcher exit ${code}); the uninstall goes on." >&2
}

remove_login_entry() {
    # The account's ${XDG_CONFIG_HOME:-~/.config}/autostart/sethlans.desktop, when
    # its TryExec= line points into this folder. Best effort: never fails the uninstall.
    local user="" uid=""
    if [ "${USER_GIVEN}" -eq 1 ]; then
        user="${TARGET_USER}"
    else
        user="${SUDO_USER:-}"
    fi
    case "${user}" in
        ""|-*|*[!\ -~]*) return 0 ;;
    esac
    uid="$(id -u "${user}" 2>/dev/null)" || return 0
    if [ "${uid}" = "0" ] && [ "${USER_GIVEN}" -eq 0 ]; then
        return 0
    fi
    command -v runuser >/dev/null 2>&1 || return 0
    # Quoted for the user's shell: the folder is matched as text, not as a pattern.
    local want command
    want="$(printf '%q' "TryExec=${INSTALL_DIR}/")"
    command='f="${XDG_CONFIG_HOME:-$HOME/.config}/autostart/sethlans.desktop"; [ -f "$f" ] && [ ! -L "$f" ] || exit 0; '
    command+='ours=0; while IFS= read -r line || [ -n "$line" ]; do case "$line" in '"${want}"'*) ours=1 ;; esac; done < "$f"; '
    command+='[ "$ours" -eq 1 ] && rm -f -- "$f"; exit 0'
    if runuser -l "${user}" -c "${command}" </dev/null >/dev/null 2>&1; then
        echo "Checked the start-at-login entry of ${user}."
    else
        echo "[WARNING] Could not check the start-at-login entry of ${user}; the uninstall goes on." >&2
    fi
}

remove_install_entries() {
    # Only what install.sh put there; the marker last. Then the folder, if empty.
    local name path
    for name in ${INSTALL_ENTRIES}; do
        [ "${name}" = "${INSTALL_MARKER}" ] && continue
        path="${INSTALL_DIR}/${name}"
        if [ "${name}" = "bin" ] && [ -d "${path}" ] && [ ! -L "${path}" ]; then
            rm -rf -- "${path}"
        elif [ -L "${path}" ] || [ -f "${path}" ]; then
            rm -f -- "${path}"
        fi
    done
    rm -f -- "${INSTALL_DIR:?}/${INSTALL_MARKER}"
    if rmdir -- "${INSTALL_DIR}" 2>/dev/null; then
        echo "Removed install directory: ${INSTALL_DIR}"
    else
        # shellcheck disable=SC2012 # names for the admin to read, filtered to printable ASCII
        echo "[WARNING] Kept ${INSTALL_DIR}: it holds files Sethlans did not install:" \
            "$(ls -A -- "${INSTALL_DIR}" | printable | tr '\n' ' ')" >&2
    fi
}

remove_program_files() {
    # Remove the system symlink if it is this install's
    if [ -L "${SYMLINK_PATH}" ] && [ "$(readlink -- "${SYMLINK_PATH}")" = "${INSTALL_DIR}/sethlans" ]; then
        rm -f -- "${SYMLINK_PATH}"
        echo "Removed symlink: ${SYMLINK_PATH}"
    fi

    # Remove desktop entry
    if [ -f "${DESKTOP_FILE}" ]; then
        rm -f -- "${DESKTOP_FILE}"
        if command -v update-desktop-database &>/dev/null; then
            update-desktop-database "${DESKTOP_DIR}" 2>/dev/null || true
        fi
        echo "Removed desktop entry."
    fi

    # Remove icon
    if [ -f "${ICON_FILE}" ]; then
        rm -f -- "${ICON_FILE}"
        if command -v gtk-update-icon-cache &>/dev/null; then
            gtk-update-icon-cache -f "${ICON_THEME_DIR}/" 2>/dev/null || true
        fi
    fi

    # After the data removal, which runs the launcher from here
    remove_install_entries
}

main() {
    parse_args "$@"
    require_root "$@"
    check_install_dir
    decide_about_data

    echo "--- Uninstalling Sethlans from ${INSTALL_DIR} ---"
    stop_processes
    if [ "${REMOVE_DATA}" -eq 1 ]; then
        remove_user_data
    fi
    remove_login_entry
    remove_program_files

    if [ "${REMOVE_DATA}" -eq 0 ]; then
        if [ -z "${TARGET_USER}" ] || [ "${DATA_STATE}" = "none" ]; then
            no_data_notice
        else
            echo "Kept: the projects, renders, settings and database of ${TARGET_USER}, in:"
            show_data_folders
        fi
    elif [ "${DATA_FAILED}" -eq 1 ]; then
        echo "[WARNING] Some Sethlans data of ${TARGET_USER} could not be removed; see the warnings above. It is in:" >&2
        show_data_folders >&2
    fi
    echo "--- Sethlans uninstalled ---"
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
