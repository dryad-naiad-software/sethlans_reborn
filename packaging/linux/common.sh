# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# shellcheck shell=bash disable=SC2034  # the settings below are used by the scripts that source this

# Shared pieces of install.sh and uninstall.sh (FR-IN-3, FR-IN-5). Sourced,
# never run: install.sh sources it from the .run's extract folder and
# installs it next to uninstall.sh, which sources it from the install folder.
#
# The scripts run with LC_ALL=C, so the printable-ASCII checks below work on
# bytes and printf %q never writes $'...'.

# The file that marks a folder as a Sethlans install folder.
INSTALL_MARKER=".sethlans-install"
# What install.sh puts in the install folder; uninstall.sh removes only these.
INSTALL_ENTRIES="bin sethlans LICENSE.txt version.json uninstall.sh common.sh ${INSTALL_MARKER}"
# Where the per-run result folders are made (as the target user).
RESULT_BASE="/tmp"
RESULT_DIR=""
# The launcher's result is one short JSON line; never read more than this.
RESULT_MAX_BYTES=65536
# Where the running programs are looked up.
PROC_DIR="/proc"
TARGET_USER=""
USER_GIVEN=0

# Never an install folder, after canonicalisation: exact matches...
SYSTEM_DIRS="/ /bin /boot /dev /etc /home /lib /lib32 /lib64 /libx32 /media /mnt /opt /proc /root /run
    /sbin /snap /srv /sys /tmp /usr /var /usr/bin /usr/sbin /usr/lib /usr/lib32 /usr/lib64 /usr/libexec
    /usr/include /usr/share /usr/src /usr/local /usr/local/bin /usr/local/sbin /usr/local/lib
    /usr/local/share /usr/local/include /usr/local/src /var/lib /var/tmp /var/opt"
# ...and these folders with anything under them.
SYSTEM_TREES="/bin /boot /dev /etc /proc /sbin /sys /usr/bin /usr/sbin"

fail() {
    # fail <exit code> <message...>
    local code="$1"
    shift
    echo "[ERROR] $*" >&2
    exit "${code}"
}

printable() {
    # Text from the user's side (launcher output, result files) on its way to
    # the admin's terminal: printable ASCII, tabs and newlines only.
    LC_ALL=C tr -cd '\011\012\040-\176'
}

refuse_unprintable() {
    # refuse_unprintable <what> <value>: the value goes into a shell command line.
    case "$2" in
        *[!\ -~]*)
            fail 2 "$1 holds a character outside printable ASCII; use a plain ASCII path: $(printf '%s' "$2" | printable)"
            ;;
    esac
}

is_system_dir() {
    # is_system_dir <canonical path>: true for / and the system folders above.
    local dir
    for dir in ${SYSTEM_DIRS}; do
        [ "$1" = "${dir}" ] && return 0
    done
    for dir in ${SYSTEM_TREES}; do
        case "$1" in
            "${dir}"/*) return 0 ;;
        esac
    done
    return 1
}

# The rule for install folders (standard folders only).
ROOT_ONLY_RULE="Sethlans installs only into a folder that root owns and nobody else can write to (the default is /opt/sethlans)."

# uninstall.sh carries a copy of this function, to check its folder before it
# sources this file; a test keeps the two the same.
root_only_chain() {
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

pids_running_from() {
    # pids_running_from <canonical folder>: the PIDs whose executable is under
    # <folder>/, whoever runs them. By the program file, so a shell, an editor or
    # this script is never taken for Sethlans. A file deleted since the start
    # ("... (deleted)") still counts.
    local entry pid exe
    for entry in "${PROC_DIR}"/[0-9]*; do
        pid="${entry##*/}"
        case "${pid}" in
            *[!0-9]*) continue ;;
        esac
        exe="$(readlink -- "${entry}/exe" 2>/dev/null)" || continue
        case "${exe}" in
            "$1"/*) ;;
            *) continue ;;
        esac
        # A container with its own files at the same path is not this folder. One that
        # has this folder mounted in runs the same file, and counts.
        if [ -e "${entry}/root" ] && ! [ "${entry}/root" -ef / ] && ! [ "${entry}/exe" -ef "${exe}" ]; then
            continue
        fi
        printf '%s\n' "${pid}"
    done
}

require_runuser() {
    command -v runuser >/dev/null 2>&1 \
        || fail 2 "runuser (util-linux) is needed to run Sethlans as ${TARGET_USER}, and it is not installed. $1"
}

resolve_target_user() {
    # resolve_target_user <what needs it> <what did not happen>: --user, else the
    # account that ran sudo. Root only by name (--user=root).
    if [ "${USER_GIVEN}" -eq 0 ]; then
        TARGET_USER="${SUDO_USER:-}"
        if [ -z "${TARGET_USER}" ]; then
            fail 2 "$1 needs an account. Run with sudo from that account, or pass --user=<name>. $2"
        fi
    fi
    case "${TARGET_USER}" in
        ""|-*|*[!\ -~]*) fail 2 "Not a valid account name: '$(printf '%s' "${TARGET_USER}" | printable)'. $2" ;;
    esac
    local uid
    if ! uid="$(id -u "${TARGET_USER}" 2>/dev/null)"; then
        fail 2 "User '${TARGET_USER}' does not exist. $2"
    fi
    if [ "${uid}" = "0" ] && { [ "${USER_GIVEN}" -eq 0 ] || [ "${TARGET_USER}" != "root" ]; }; then
        fail 2 "Refusing to use root ('${TARGET_USER}') for $1. Pass --user=<name> for the account that runs Sethlans, or --user=root if root really should. $2"
    fi
}

make_result_dir() {
    # A new folder made by the user itself (mktemp: mode 0700), so root never
    # chowns anything. Its name is checked before use. Returns 1 (with the
    # reason on stderr) when it cannot be made.
    local dir
    if ! dir="$(runuser -u "${TARGET_USER}" -- mktemp -d -p "${RESULT_BASE}" sethlans-result.XXXXXXXX </dev/null)"; then
        echo "[ERROR] Could not make a result folder in ${RESULT_BASE} as ${TARGET_USER}." >&2
        return 1
    fi
    local name="${dir#"${RESULT_BASE}/"}"
    case "${dir}" in
        "${RESULT_BASE}/sethlans-result."?*) ;;
        *) name="/" ;;
    esac
    case "${name}" in
        sethlans-result.*[!A-Za-z0-9]*|/)
            echo "[ERROR] mktemp gave an unexpected result folder name." >&2
            return 1
            ;;
    esac
    RESULT_DIR="${dir}"
    trap remove_result_dir EXIT
}

remove_result_dir() {
    if [ -n "${RESULT_DIR}" ]; then
        runuser -u "${TARGET_USER}" -- rm -rf -- "${RESULT_DIR}" </dev/null 2>/dev/null \
            || echo "[WARNING] Could not remove ${RESULT_DIR}" >&2
    fi
}

read_result() {
    # read_result <file>: its first bytes, read as the user so root never opens a
    # path the user controls; empty when it cannot be read.
    runuser -u "${TARGET_USER}" -- head -c "${RESULT_MAX_BYTES}" -- "$1" </dev/null 2>/dev/null || true
}

result_ok() {
    # result_ok <raw result>: the launcher writes {"ok": true, ...} with "ok" first.
    case "$1" in
        '{"ok": true,'*) return 0 ;;
    esac
    return 1
}
