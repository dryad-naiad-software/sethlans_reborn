# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

<#
.SYNOPSIS
    Trigger the self-hosted CI workflow on demand.

.DESCRIPTION
    Self-hosted CI is trigger-only by design (#134). The self-hosted
    Linux GPU box and self-hosted Apple Silicon MacBook are the
    maintainer's personal hardware - they do NOT auto-fire on push
    or PR. This wrapper invokes
    .github/workflows/python-ci-self-hosted.yml via the GitHub CLI.

    By default the wrapper targets the current branch (resolved with
    `git symbolic-ref --short HEAD`); pass -Ref to override (handy
    for triggering against a tag or someone else's branch). The
    workflow's `ref` input is also wired into actions/checkout so the
    job tests the requested ref, not just the workflow file ref.

    -Target picks which self-hosted runner runs, so each machine's
    hardware can be tested on its own: "all" (default) runs both,
    "linux-gpu" only the self-hosted Linux GPU runner, "macos" only
    the self-hosted Apple Silicon runner. The job that is not chosen
    shows as skipped in the run.

    The cloud-runner CI (GitHub-hosted ubuntu/windows/macos matrix in
    python-ci.yml, plus docker-test.yml / docker-publish.yml) still
    auto-fires on push and PR - this script does NOT need to be run
    for those.

.PARAMETER Ref
    Git ref (branch, tag, or SHA) to test. Defaults to the current
    branch, falling back to "master" if the working tree is in a
    detached-HEAD state.

.PARAMETER Target
    Which self-hosted runner to use: all (default), linux-gpu, or
    macos. Any other value is refused before anything is dispatched.

.PARAMETER Help
    Show the help block and exit.

.EXAMPLE
    pwsh tools/run_ci.ps1
    pwsh tools/run_ci.ps1 -Ref master
    pwsh tools/run_ci.ps1 -Ref my-feature-branch
    pwsh tools/run_ci.ps1 -Target linux-gpu
    pwsh tools/run_ci.ps1 -Ref master -Target macos
    pwsh tools/run_ci.ps1 -Help

.NOTES
    PLATFORM
        Windows, Linux, or macOS (PowerShell 7+).

    MINIMUM REQUIREMENTS
        - gh (GitHub CLI) on PATH, authenticated against the
          dryad-naiad-software/sethlans_reborn repo
          (`gh auth status` to verify).
        - git on PATH (only used to resolve the current branch when
          -Ref is omitted).

    The run name shows the ref and the target.

    Tip: tail the run with `gh run watch` after dispatch.

    Last Modified: 2026-12-03
#>

[CmdletBinding()]
param(
    [string]$Ref = "",
    [ValidateSet("all", "linux-gpu", "macos", IgnoreCase = $false)]
    [string]$Target = "all",
    [switch]$Help
)

$ErrorActionPreference = "Stop"

if ($Help) {
    Get-Help $MyInvocation.MyCommand.Path -Full
    exit 0
}

$Workflow = "python-ci-self-hosted.yml"

# --- gh availability ---
if (-not (Get-Command gh -ErrorAction SilentlyContinue)) {
    Write-Error "gh (GitHub CLI) not found on PATH. Install from https://cli.github.com/ and run 'gh auth login'."
    exit 1
}

# --- Resolve ref ---
if ([string]::IsNullOrEmpty($Ref)) {
    try {
        $Ref = (& git symbolic-ref --short HEAD 2>$null).Trim()
        if ([string]::IsNullOrEmpty($Ref)) { throw "empty" }
    } catch {
        $Ref = "master"
        Write-Warning "Not on a branch (detached HEAD?) - falling back to 'master'."
    }
}

# The target input is sent only when it is not the default: GitHub
# refuses inputs the ref's workflow file does not declare, so a branch
# cut before the input existed still dispatches with the default.
$DispatchArgs = @("-f", "ref=$Ref")
if ($Target -ne "all") {
    $DispatchArgs += @("-f", "target=$Target")
}

Write-Host "Dispatching $Workflow on ref '$Ref' (target: $Target)..."
& gh workflow run $Workflow --ref $Ref @DispatchArgs
if ($LASTEXITCODE -ne 0) {
    Write-Error "gh workflow run failed (exit $LASTEXITCODE)."
    exit $LASTEXITCODE
}

Write-Host ""
Write-Host "Dispatched. Tip:"
Write-Host "  gh run list --workflow=$Workflow --limit 1"
Write-Host "  gh run watch     # interactively follow the most recent run"
