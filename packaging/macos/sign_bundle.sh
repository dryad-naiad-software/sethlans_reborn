#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Sign a staged macOS .app bundle with a Developer ID identity, inside-out
# and without the deprecated `codesign --deep` (#237, #367).
#
# Usage: SIGNING_IDENTITY="Developer ID Application: ..." \
#        packaging/macos/sign_bundle.sh <path/to/Sethlans.app>
#
# build_dmg.sh calls this on the STAGED bundle, after every write into
# Contents/ (executable rename, component copies, Info.plist, icon,
# version.json): signing dist/Sethlans.app before that would be undone by
# those writes. Order: every Mach-O file (deepest first), then each
# *.framework/Versions/<v> directory (never the Current link), then each
# nested .app (deepest first; there is none today), then the outer bundle
# last. Entitlements go on executables and .app bundles only, not on dylibs,
# bundles or frameworks.
# The main executable may be signed before the libraries beside it; the last,
# outer signature settles the whole bundle.
# SIGNING_IDENTITY=- signs ad hoc (no secure timestamp), for trial builds.

set -euo pipefail

BUNDLE="${1:?Usage: sign_bundle.sh <path/to/Sethlans.app>}"
IDENTITY="${SIGNING_IDENTITY:?SIGNING_IDENTITY is not set}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
ENTITLEMENTS="${ENTITLEMENTS:-${SCRIPT_DIR}/entitlements.plist}"

if [ ! -d "${BUNDLE}" ]; then
    echo "[ERROR] bundle not found: ${BUNDLE}" >&2
    exit 1
fi

# Longest paths first, so a nested item is always signed before the
# item that contains it.
deepest_first() {
    awk -F/ '{ print NF "\t" $0 }' | sort -rn | cut -f2-
}

# sign <path> [entitled]: the second argument adds the entitlements.
sign() {
    local args=(--force --options runtime)
    if [ "${IDENTITY}" != "-" ]; then
        args+=(--timestamp)
    fi
    if [ "${2:-}" = "entitled" ]; then
        args+=(--entitlements "${ENTITLEMENTS}")
    fi
    codesign "${args[@]}" --sign "${IDENTITY}" "$1"
}

echo "--- Signing Mach-O files in ${BUNDLE} ---"
find "${BUNDLE}" -type f | deepest_first | while IFS= read -r file; do
    kind="$(file -b "${file}")"
    case "${kind}" in
        *Mach-O*executable*) sign "${file}" entitled ;;
        *Mach-O*) sign "${file}" ;;
    esac
done

echo "--- Signing frameworks ---"
find "${BUNDLE}" -type d -path "*.framework/Versions/*" ! -path "*.framework/Versions/*/*" | deepest_first | while IFS= read -r version; do
    sign "${version}"
done

echo "--- Signing nested .app bundles ---"
find "${BUNDLE}" -mindepth 1 -type d -name "*.app" | deepest_first | while IFS= read -r app; do
    sign "${app}" entitled
done

echo "--- Signing outer bundle ---"
sign "${BUNDLE}" entitled
