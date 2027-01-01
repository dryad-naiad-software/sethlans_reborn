#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Linux install script embedded in the makeself .run archive (FR-IN-3).
#
# Install only:       sudo ./sethlans-<version>-linux-x64.run
# Install and set up: sudo ./sethlans-<version>-linux-x64.run -- \
#                         --setup-file=<answers file> [--user=<name>]
#
# makeself takes its own options before "--"; everything after it is passed
# to this script.
#
# Without --setup-file, setup happens in the browser on the first start.
# With it, after the files are installed, the launcher sets up from the
# answers file as the target account (default: the account that ran sudo):
#
#   runuser -l <user> -c '<prefix>/bin/launcher/run_launcher --setup-file <path>
#                         --setup-only --setup-result <new file>'
#
# so the answers file is read and checked as that account, and the
# account's own login environment (XDG_DATA_HOME) decides where the
# settings go. A failed setup fails the install.
#
# When Sethlans runs from the install folder, the installer says so and exits 1
# before it changes anything (#924). It never stops Sethlans itself.

set -euo pipefail
export LC_ALL=C

SOURCE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=common.sh
source "${SOURCE_DIR}/common.sh"

# --- Defaults ---
PREFIX="/opt/sethlans"
SYMLINK_PATH="/usr/local/bin/sethlans"
DESKTOP_DIR="/usr/share/applications"
ICON_THEME_DIR="/usr/share/icons/hicolor"
ICON_DIR="${ICON_THEME_DIR}/512x512/apps"
SETUP_FILE=""
SETUP_FILE_GIVEN=0
NOT_INSTALLED="Nothing was installed."

usage() {
    echo "Usage: sudo ./sethlans-<version>-linux-x64.run -- [OPTIONS]"
    echo "   or: sudo ./install.sh [OPTIONS]   (from the extracted archive)"
    echo ""
    echo "Options:"
    echo "  --prefix=<path>       Install location (default: /opt/sethlans)"
    echo "  --setup-file=<path>   Set up from this answers file after installing"
    echo "  --user=<name>         Account to set up (default: the account that ran sudo;"
    echo "                        root only as --user=root)"
    echo ""
    echo "Without --setup-file, the setup page opens on the first start."
}

parse_args() {
    while [ $# -gt 0 ]; do
        case "$1" in
            --prefix=*)
                PREFIX="${1#*=}"
                ;;
            --setup-file=*)
                SETUP_FILE="${1#*=}"
                SETUP_FILE_GIVEN=1
                ;;
            --user=*)
                TARGET_USER="${1#*=}"
                USER_GIVEN=1
                ;;
            --help|-h)
                usage
                exit 0
                ;;
            --prefix|--setup-file|--user)
                fail 2 "$1 needs a value: $1=<value>"
                ;;
            *)
                usage >&2
                fail 2 "Unknown option: $1 (unattended setup takes an answers file: --setup-file=<path>). ${NOT_INSTALLED}"
                ;;
        esac
        shift
    done
    if [ "${SETUP_FILE_GIVEN}" -eq 1 ] && [ -z "${SETUP_FILE}" ]; then
        fail 2 "--setup-file needs the path of the answers file."
    fi
    if [ "${USER_GIVEN}" -eq 1 ] && [ "${SETUP_FILE_GIVEN}" -eq 0 ]; then
        fail 2 "--user is only used with --setup-file."
    fi
}

check_prefix() {
    refuse_unprintable "--prefix" "${PREFIX}"
    case "${PREFIX}" in
        /*) ;;
        *) fail 1 "--prefix must be an absolute path: ${PREFIX}" ;;
    esac
    PREFIX="$(realpath -m -- "${PREFIX}")" || fail 1 "--prefix could not be resolved: ${PREFIX}"
    refuse_unprintable "--prefix (resolved)" "${PREFIX}"
    if is_system_dir "${PREFIX}"; then
        fail 1 "Cannot install to ${PREFIX}: a system folder. Use a folder of its own, e.g. /opt/sethlans."
    fi
    if ! root_only_chain "${PREFIX}"; then
        fail 1 "Cannot install to ${PREFIX}: ${ROOT_ONLY_RULE}"
    fi
    if [ -e "${PREFIX}" ] && [ ! -d "${PREFIX}" ]; then
        fail 1 "Cannot install to ${PREFIX}: it is not a folder."
    fi
    if [ -d "${PREFIX}" ] && [ ! -f "${PREFIX}/${INSTALL_MARKER}" ] && [ -n "$(ls -A -- "${PREFIX}")" ]; then
        fail 1 "Cannot install to ${PREFIX}: it holds other files and is not a Sethlans install folder (no ${INSTALL_MARKER}). Use an empty or new folder."
    fi
}

require_root() {
    if [ "$(id -u)" -ne 0 ]; then
        echo "[ERROR] This installer requires root privileges. Run it with sudo:" >&2
        echo "  sudo ./sethlans-<version>-linux-x64.run -- $*" >&2
        echo "  (options for this script go after --; from the extracted archive: sudo $0 $*)" >&2
        exit 1
    fi
}

resolve_setup_file() {
    # runuser -l starts in the user's home, so the path must be absolute. A relative
    # one is taken from where the .run was started (makeself's USER_PWD).
    case "${SETUP_FILE}" in
        /*) ;;
        *) SETUP_FILE="${USER_PWD:-${PWD}}/${SETUP_FILE}" ;;
    esac
    refuse_unprintable "--setup-file" "${SETUP_FILE}"
}

check_setup_file_readable() {
    # Before anything is installed: the account itself must be able to read the file.
    if ! runuser -u "${TARGET_USER}" -- test -r "${SETUP_FILE}" </dev/null; then
        fail 2 "${TARGET_USER} cannot read the answers file ${SETUP_FILE}. ${NOT_INSTALLED}"
    fi
}

refuse_while_running() {
    # An install deletes and replaces <prefix>/bin, so nothing may run from it (#924).
    # Resolved once more: bin itself could be a link.
    local bin_dir pids pid exe owner launchers=""
    if ! readlink -- "${PROC_DIR}/self/exe" >/dev/null 2>&1; then
        # Nothing can be looked up here, now or later: a refusal would block every install.
        echo "[WARNING] Could not check whether Sethlans is running (${PROC_DIR} cannot be read)." \
            "If it runs from ${PREFIX}, quit it and start it again after the install." >&2
        return 0
    fi
    bin_dir="$(realpath -m -- "${PREFIX}/bin")"
    pids="$(pids_running_from "${bin_dir}")"
    [ -n "${pids}" ] || return 0

    echo "[ERROR] Sethlans is running from ${PREFIX}:" >&2
    for pid in ${pids}; do
        exe="$(readlink -- "${PROC_DIR}/${pid}/exe" 2>/dev/null)" || exe="(just ended)"
        owner="$(stat -c '%U' -- "${PROC_DIR}/${pid}" 2>/dev/null)" || owner="unknown"
        case "${exe}" in
            "${bin_dir}/launcher/run_launcher"*) launchers="${launchers} ${pid}" ;;
        esac
        printf '  process %s, account %s: %s\n' "${pid}" "${owner}" "${exe}" | printable >&2
    done
    # The launcher stops the programs it started. Without one, each is stopped by itself.
    [ -n "${launchers}" ] || launchers=" ${pids//$'\n'/ }"
    {
        echo "Installing now would replace the program files while they are in use."
        echo "Stop Sethlans first:"
        echo "  - with a tray: choose Quit Sethlans in the tray menu of the account that runs it"
        echo "  - without a tray: sudo kill -TERM${launchers}"
        echo "A render in progress on this computer stops too: it is handed back to the manager,"
        echo "or lost if that fails. To keep it, wait until it is done."
    } >&2
    fail 1 "${NOT_INSTALLED} Nothing was changed. Run the installer again once Sethlans has stopped."
}

make_dirs() {
    # make_dirs <folder>: mkdir -p with every new folder 0755. makeself runs this
    # script under umask 077, so a plain mkdir -p would leave new parents
    # (/opt, an icon theme folder) at 0700, closed to everyone but root (#382).
    (umask 022 && mkdir -p -- "$1")
}

install_files() {
    echo "--- Installing Sethlans to ${PREFIX} ---"

    # Every file placed below gets an explicit mode: makeself extracts the
    # archive and runs this script under umask 077, so the staged files are
    # 0600/0700 and cp keeps that (#382). Files are placed with install -m,
    # or written under umask 022 and then chmod-ed.

    # --- Create install directory and copy files ---
    make_dirs "${PREFIX}"
    # Force world-traversable perms on PREFIX. Under makeself, root's umask can
    # leave mkdir at 0700, which prevents non-root processes (GNOME Shell,
    # gtk-launch) from traversing /opt/sethlans to validate the .desktop file's
    # Exec= path, causing the app to silently disappear from the app grid.
    chmod 0755 "${PREFIX}"
    # The marker tells a later install and uninstall.sh that the folder is ours.
    # Written fresh (noclobber: never through anything already at that name).
    rm -f -- "${PREFIX:?}/${INSTALL_MARKER}"
    (
        set -o noclobber
        umask 022
        printf 'Sethlans install folder. uninstall.sh removes only: %s\n' "${INSTALL_ENTRIES}" \
            > "${PREFIX}/${INSTALL_MARKER}"
    )
    chmod 644 "${PREFIX}/${INSTALL_MARKER}"
    # A reinstall replaces bin/ (cp -R into an existing bin/ would make bin/bin).
    rm -rf -- "${PREFIX:?}/bin"
    cp -R bin "${PREFIX}/bin"
    if [ -f LICENSE.txt ]; then
        install -m 0644 LICENSE.txt "${PREFIX}/LICENSE.txt"
    fi
    if [ -f version.json ]; then
        install -m 0644 version.json "${PREFIX}/version.json"
    fi

    # Create main executable symlink within install dir
    ln -sf "bin/launcher/run_launcher" "${PREFIX}/sethlans"

    # Make executables runnable
    find "${PREFIX}/bin" -type f -name "run_*" -exec chmod +x {} \;

    # Defensive: ensure the entire bin/ subtree is readable+traversable by all
    # users so non-root processes can resolve /opt/sethlans/sethlans ->
    # bin/launcher/run_launcher. Uses capital X so dirs and already-executable
    # files get +x, but plain data files don't. This is what makes bin/ work
    # under makeself's umask 077: the chmod +x above only sets u+x there, and
    # this adds read (and x where any x is set) for group and others (#382).
    # go-w: whatever the staged modes were, nobody but root can change bin/.
    chmod -R go+rX,go-w "${PREFIX}/bin"

    # --- Create system-wide symlink ---
    make_dirs "$(dirname "${SYMLINK_PATH}")"
    ln -sf "${PREFIX}/sethlans" "${SYMLINK_PATH}"
    echo "Created symlink: ${SYMLINK_PATH} -> ${PREFIX}/sethlans"

    # --- Install .desktop file ---
    if [ -f sethlans.desktop ]; then
        # A minimal system may have no applications folder yet (#384).
        make_dirs "${DESKTOP_DIR}"
        (umask 022 && sed "s|@PREFIX@|${PREFIX}|g" sethlans.desktop \
            > "${DESKTOP_DIR}/sethlans.desktop")
        chmod 644 "${DESKTOP_DIR}/sethlans.desktop"
        # Update desktop database if available
        if command -v update-desktop-database &>/dev/null; then
            update-desktop-database "${DESKTOP_DIR}" 2>/dev/null || true
        fi
        echo "Installed desktop entry."
    fi

    # --- Install icon (source PNG is 512x512) ---
    if [ -f sethlans.png ]; then
        make_dirs "${ICON_DIR}"
        # World-readable with an explicit mode. Under makeself, root's umask
        # leaves the staged PNG at 0600, and `cp` would keep it — so GNOME
        # Shell (running as the user) couldn't read the icon and the app entry
        # would fall back to the generic missing-icon placeholder (#93, #382).
        install -m 0644 sethlans.png "${ICON_DIR}/sethlans.png"
        # Update icon cache if available
        if command -v gtk-update-icon-cache &>/dev/null; then
            gtk-update-icon-cache -f "${ICON_THEME_DIR}/" 2>/dev/null || true
        fi
    fi

    # --- Install the uninstall script and the shared pieces it sources ---
    # 0755 like the other program files: reading it (or --help) needs no root;
    # running it does, which uninstall.sh checks itself.
    # common.sh first: an older uninstall.sh works with the newer common.sh, but not
    # the other way round, should an upgrade be cut off in between (#924).
    install -m 0644 common.sh "${PREFIX}/common.sh"
    install -m 0755 uninstall.sh "${PREFIX}/uninstall.sh"
}

run_unattended_setup() {
    make_result_dir || fail 2 "Sethlans is installed, but setup for ${TARGET_USER} could not start."
    local result_file="${RESULT_DIR}/setup-result.json"
    local command
    command="$(printf '%q ' "${PREFIX}/bin/launcher/run_launcher" --setup-file "${SETUP_FILE}" \
        --setup-only --setup-result "${result_file}")"

    echo "--- Setting up Sethlans for ${TARGET_USER} from ${SETUP_FILE} ---"
    # The Linux launcher has a console: its own lines, errors included, show here.
    local code=0
    runuser -l "${TARGET_USER}" -c "${command}" </dev/null 2>&1 | printable || code=$?

    local raw
    raw="$(read_result "${result_file}")"
    if [ "${code}" -eq 0 ] && result_ok "${raw}"; then
        echo "Setup done for ${TARGET_USER}."
        return 0
    fi

    echo "[ERROR] Sethlans is installed, but setup for ${TARGET_USER} failed (launcher exit ${code})." >&2
    if [ -n "${raw}" ]; then
        echo "[ERROR] Setup result: $(printf '%s' "${raw}" | printable)" >&2
    else
        echo "[ERROR] The launcher left no setup result." >&2
    fi
    echo "[ERROR] Setup log: ~${TARGET_USER}/.local/share/sethlans/logs/unattended-setup.log" >&2
    echo "        (under \$XDG_DATA_HOME/sethlans/logs/ when ${TARGET_USER}'s login sets XDG_DATA_HOME)." >&2
    if [ "${code}" -ne 0 ]; then
        exit "${code}"
    fi
    exit 2
}

main() {
    parse_args "$@"
    check_prefix
    require_root "$@"
    if [ "${SETUP_FILE_GIVEN}" -eq 1 ]; then
        resolve_target_user "--setup-file" "${NOT_INSTALLED}"
        require_runuser "${NOT_INSTALLED}"
        resolve_setup_file
        check_setup_file_readable
    fi
    refuse_while_running

    install_files

    if [ "${SETUP_FILE_GIVEN}" -eq 1 ]; then
        run_unattended_setup
        echo "--- Sethlans installed to ${PREFIX} and set up for ${TARGET_USER} ---"
        echo "${TARGET_USER} starts it with 'sethlans'."
    else
        echo "--- Sethlans installed successfully to ${PREFIX} ---"
        echo "Run 'sethlans' to start the application; setup opens in the browser."
    fi
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
    main "$@"
fi
