#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# Real-install CI check (Linux), between parts 1 and 2: the installed tray
# starts on an X11 display (#910). CI runners only (see
# install_check_linux_common.sh).
#
# Qt ends the program at once when its X11 plug-in lacks a library. So the
# tray runs alone on a virtual display, with a data folder of its own, and has
# to be still running when `timeout` stops it (exit code 124).
#
# Usage: bash tools/ci/install_check_linux_tray.sh

# shellcheck source=install_check_linux_common.sh
source "$(dirname "${BASH_SOURCE[0]}")/install_check_linux_common.sh"
load_prefix

RUN_SECONDS=10
TRAY_LOG="${WORK}/tray-output.log"

code=0
env -u WAYLAND_DISPLAY QT_QPA_PLATFORM=xcb QT_DEBUG_PLUGINS=1 XDG_DATA_HOME="${WORK}/tray-data" \
    xvfb-run -a timeout --kill-after=10 "${RUN_SECONDS}" "${PREFIX}/bin/tray_helper/run_tray_helper" \
    </dev/null >"${TRAY_LOG}" 2>&1 || code=$?
if [ "${code}" -ne 124 ]; then
    tail -n 60 -- "${TRAY_LOG}" || true
    fail "the installed tray did not keep running on an X11 display (exit ${code})"
fi
grep -q "Tray phase:" -- "${TRAY_LOG}" || { tail -n 60 -- "${TRAY_LOG}"; fail "the installed tray did not get as far as its menu"; }
pass "the installed tray runs on an X11 display"
