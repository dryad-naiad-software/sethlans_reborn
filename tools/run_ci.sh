#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later
#
# SYNOPSIS
#     Trigger the self-hosted CI workflow on demand.
#
# DESCRIPTION
#     Self-hosted CI is trigger-only by design (#134). The self-hosted
#     Linux GPU box and self-hosted Apple Silicon MacBook are the
#     maintainer's personal hardware — they do NOT auto-fire on push
#     or PR. This wrapper invokes
#     `.github/workflows/python-ci-self-hosted.yml` via the GitHub CLI.
#
#     By default the wrapper targets the current branch (resolved with
#     `git symbolic-ref --short HEAD`); pass --ref to override (handy
#     for triggering against a tag or someone else's branch). The
#     workflow's `ref` input is also wired into actions/checkout so the
#     job tests the requested ref, not just the workflow file ref.
#
#     --target picks which self-hosted runner runs, so each machine's
#     hardware can be tested on its own:
#       all        both runners (default)
#       linux-gpu  only the self-hosted Linux GPU runner
#       macos      only the self-hosted Apple Silicon runner
#     The job that is not chosen shows as skipped in the run.
#
#     The cloud-runner CI (GitHub-hosted ubuntu/windows/macos matrix in
#     python-ci.yml, plus docker-test.yml / docker-publish.yml) still
#     auto-fires on push and PR — this script does NOT need to be run
#     for those.
#
# PLATFORM
#     Linux, macOS, or Windows (Git Bash / WSL). Pure shell + gh CLI.
#
# MINIMUM REQUIREMENTS
#     - gh (GitHub CLI) on PATH, authenticated against the
#       dryad-naiad-software/sethlans_reborn repo
#       (`gh auth status` to verify).
#     - git on PATH (only used to resolve the current branch when
#       --ref is omitted).
#
# USAGE
#     bash tools/run_ci.sh
#     bash tools/run_ci.sh --ref master
#     bash tools/run_ci.sh --ref my-feature-branch
#     bash tools/run_ci.sh --target linux-gpu
#     bash tools/run_ci.sh --ref master --target=macos
#     bash tools/run_ci.sh --help
#
# NOTES
#     Last Modified: 2026-12-03
#     --target is checked before anything is dispatched; an unknown
#     value exits 1 without calling gh.
#     The run name shows the ref and the target.
#     Tip: tail the run with `gh run watch` after dispatch.

set -euo pipefail

WORKFLOW="python-ci-self-hosted.yml"
REF=""
TARGET="all"
VALID_TARGETS="all linux-gpu macos"

print_help() {
  # The header comment block: every line from line 2 up to the first
  # line that is not a comment.
  awk 'NR == 1 { next } /^#/ { print; next } { exit }' "${BASH_SOURCE[0]}"
}

# --- Args ---
while [ $# -gt 0 ]; do
  case "$1" in
    --ref)
      if [ $# -lt 2 ]; then
        echo "ERROR: --ref requires a value (e.g. --ref master)" >&2
        exit 1
      fi
      REF="$2"
      shift 2
      ;;
    --ref=*)
      REF="${1#--ref=}"
      shift
      ;;
    --target)
      if [ $# -lt 2 ]; then
        echo "ERROR: --target requires a value ($VALID_TARGETS)" >&2
        exit 1
      fi
      TARGET="$2"
      shift 2
      ;;
    --target=*)
      TARGET="${1#--target=}"
      shift
      ;;
    -h|--help)
      print_help
      exit 0
      ;;
    *)
      echo "ERROR: unknown arg: $1" >&2
      echo "Run with --help for usage." >&2
      exit 1
      ;;
  esac
done

# --- Validate target ---
case "$TARGET" in
  all|linux-gpu|macos) ;;
  *)
    echo "ERROR: invalid --target '$TARGET' (expected one of: $VALID_TARGETS)" >&2
    exit 1
    ;;
esac

# --- gh availability ---
if ! command -v gh >/dev/null 2>&1; then
  echo "ERROR: gh (GitHub CLI) not found on PATH." >&2
  echo "Install from https://cli.github.com/ and run 'gh auth login'." >&2
  exit 1
fi

# --- Resolve ref ---
if [ -z "$REF" ]; then
  if REF=$(git symbolic-ref --short HEAD 2>/dev/null); then
    :
  else
    REF="master"
    echo "WARN: not on a branch (detached HEAD?) — falling back to 'master'." >&2
  fi
fi

# The target input is sent only when it is not the default: GitHub
# refuses inputs the ref's workflow file does not declare, so a branch
# cut before the input existed still dispatches with the default.
DISPATCH_ARGS=(-f "ref=$REF")
if [ "$TARGET" != "all" ]; then
  DISPATCH_ARGS+=(-f "target=$TARGET")
fi

echo "Dispatching $WORKFLOW on ref '$REF' (target: $TARGET)..."
gh workflow run "$WORKFLOW" --ref "$REF" "${DISPATCH_ARGS[@]}"
echo ""
echo "Dispatched. Tip:"
echo "  gh run list --workflow=$WORKFLOW --limit 1"
echo "  gh run watch     # interactively follow the most recent run"
