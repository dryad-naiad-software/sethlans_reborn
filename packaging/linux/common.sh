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
# What find_data_folders learned about TARGET_USER, as text to show (shown_text).
DATA_STATE="unknown"    # found, none or unknown
SETTINGS_SHOWN=""
DATA_SHOWN=""
# The longest wait for the account's login shell to say it.
LOOKUP_SECONDS=30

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

# --- uninstall.sh: keep or remove the data (issue #953) ---

on_terminal() {
    # Questions go to stderr and answers come from stdin, so both must be a terminal.
    [ -t 0 ] && [ -t 2 ]
}

shown_text() {
    # A path from the user's side, only ever printed: every control character, also
    # the two-byte ones of UTF-8, becomes a "?"; letters such as an e-acute stay.
    LC_ALL=C tr '\000-\011\013-\037\177' '?' | LC_ALL=C sed 's/\xc2[\x80-\x9f]/?/g'
}

find_data_folders() {
    # Where TARGET_USER's data is. Looked up in that account's own login shell, so
    # root neither reads nor follows its files; the answers are text to show.
    DATA_STATE="unknown"
    command -v runuser >/dev/null 2>&1 || return 0
    # No single quote in here: the whole script goes to sh in single quotes, so the
    # account's own shell may be any. The markers, each at the start of a line, set the
    # answers apart from what a login profile prints.
    local script line end
    script='s="${XDG_DATA_HOME:-$HOME/.local/share}/sethlans"; '
    script+='if [ -e "$s" ] || [ -L "$s" ]; then printf "\nsethlans-found:%s\n" "$s"; else printf "\nsethlans-none:%s\n" "$s"; fi; '
    script+='if [ -f "$s/sethlans.ini" ]; then printf "sethlans-data:"; '
    script+='sed -n "/^\[paths\]/,/^\[/s/^data_dir[[:space:]]*[=:][[:space:]]*//p" "$s/sethlans.ini" | head -n 1; echo; fi; '
    script+='echo "sethlans-end:"'
    # Read up to the end marker, not to the end of the output: a program the login
    # profile left in the background can hold that open for good. No filter in the pipe
    # either, it would keep the answers back until then.
    end=$((SECONDS + LOOKUP_SECONDS))
    while [ "${SECONDS}" -lt "${end}" ] && IFS= read -r -n 4096 -t "$((end - SECONDS))" line; do
        case "${line}" in
            sethlans-found:*) DATA_STATE="found"; SETTINGS_SHOWN="$(printf '%s' "${line#*:}" | shown_text)" ;;
            sethlans-none:*) DATA_STATE="none"; SETTINGS_SHOWN="$(printf '%s' "${line#*:}" | shown_text)" ;;
            sethlans-data:*) DATA_SHOWN="$(printf '%s' "${line#*:}" | shown_text)" ;;
            sethlans-end:) break ;;
        esac
    done < <(runuser -l "${TARGET_USER}" -c "exec sh -c '${script}'" </dev/null 2>/dev/null)
    [ "${DATA_SHOWN}" != "${SETTINGS_SHOWN}" ] || DATA_SHOWN=""
}

show_data_folders() {
    if [ "${DATA_STATE}" = "found" ]; then
        printf '  %s\n' "${SETTINGS_SHOWN}"
        if [ -n "${DATA_SHOWN}" ]; then printf '  %s\n' "${DATA_SHOWN}"; fi
    else
        echo "  .local/share/sethlans in the home folder of ${TARGET_USER} (the usual place;"
        echo "  it could not be looked up)"
    fi
}

no_data_notice() {
    # Nothing to ask about: no account is known, or it has no data.
    if [ -z "${TARGET_USER}" ]; then
        echo "No account is named, so no Sethlans data was looked for."
    else
        printf 'No Sethlans data was found for %s (there is no %s).\n' "${TARGET_USER}" "${SETTINGS_SHOWN}"
    fi
    echo "Projects and renders of any other account stay where they are, usually in"
    echo ".local/share/sethlans in its home folder."
}

ask_word() {
    # ask_word <prompt> <word>...: the typed word, in ANSWER. There is no default, and
    # the end of the input is no answer either.
    local prompt="$1" word
    shift
    while :; do
        printf '%s: ' "${prompt}" >&2
        if ! read -r ANSWER; then
            echo "" >&2
            fail 1 "No answer. Nothing was stopped or removed."
        fi
        ANSWER="${ANSWER,,}"
        for word in "$@"; do
            [ "${ANSWER}" = "${word}" ] && return 0
        done
    done
}

ask_about_data() {
    # Sets ANSWER to keep or remove. Called on a terminal, before anything is stopped.
    if [ -z "${TARGET_USER}" ] || [ "${DATA_STATE}" = "none" ]; then
        {
            no_data_notice
            echo "To be asked about another account's data, press Ctrl-C and run this again with"
            echo "--user=<name>."
        } >&2
        ask_word "Type continue to remove only the program" continue
        ANSWER="keep"
        return 0
    fi
    {
        echo "What should happen to the projects, renders, settings and database of ${TARGET_USER}?"
        echo "They are in:"
        show_data_folders
        echo ""
        echo "  keep    They stay there for a later install."
        echo "  remove  They are removed for good. This cannot be undone. Your own files inside"
        echo "          Sethlans's folders go too; files beside those folders stay."
        echo "          A database or Unreal cache you put elsewhere stays."
        echo ""
        echo "The program itself is removed either way. Ctrl-C stops here and changes nothing."
    } >&2
    ask_word "Type keep or remove" keep remove
}

decide_about_data() {
    # Before anything is stopped or removed: whose data, where it is, and what
    # happens to it. An account or option that cannot be used ends it here.
    if [ "${REMOVE_DATA}" -eq 1 ]; then
        resolve_target_user "--remove-data" "${NOT_REMOVED}"
        require_runuser "${NOT_REMOVED}"
    elif [ "${USER_GIVEN}" -eq 1 ]; then
        resolve_target_user "--user" "${NOT_REMOVED}"
    elif (resolve_target_user "" "") 2>/dev/null; then
        TARGET_USER="${SUDO_USER}"
    fi
    [ -z "${TARGET_USER}" ] || find_data_folders
    if ! on_terminal || [ "${KEEP_DATA}" -eq 1 ]; then
        return 0
    fi
    if [ "${REMOVE_DATA}" -eq 1 ]; then
        if [ "${DATA_STATE}" = "none" ]; then
            no_data_notice >&2
            fail 2 "${NOT_REMOVED} Name the account that runs Sethlans with --user=<name>, or use --keep-data to remove only the program."
        fi
        return 0
    fi
    ask_about_data
    if [ "${ANSWER}" = "remove" ]; then
        require_runuser "${NOT_REMOVED}"
        REMOVE_DATA=1
    fi
}
