# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

<#
.SYNOPSIS
    Shared paths and helpers of the Windows real-install CI checks.

.DESCRIPTION
    Dot-sourced by tools/ci/install_check_win_install.ps1, _run.ps1 and
    _uninstall.ps1, which build-installers.yml runs one after the other on
    a GitHub-hosted windows runner (elevated administrator). They install
    the real NSIS installer into Program Files, change the machine's
    firewall and use the runner account's own %LOCALAPPDATA%\Sethlans, so
    they are for throwaway CI machines only, never a workstation.

    Everything the three scripts share lives under $env:RUNNER_TEMP\
    sethlans-install-ci (made owner-only by the first one). Every failed
    check throws with "INSTALL CHECK FAILED:" and the reason.
#>

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Throwaway GitHub-hosted runners only: self-hosted runners (real machines) set RUNNER_TEMP too.
if ($env:RUNNER_ENVIRONMENT -cne 'github-hosted') {
    throw "INSTALL CHECK FAILED: RUNNER_ENVIRONMENT is '$env:RUNNER_ENVIRONMENT', not 'github-hosted'. These checks install into Program Files, change the firewall and remove Sethlans data, so they run only on GitHub-hosted runners. Nothing was changed."
}
if (-not $env:RUNNER_TEMP) { throw "INSTALL CHECK FAILED: RUNNER_TEMP is not set; these checks run only on CI runners." }

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$FilesHelper = Join-Path $PSScriptRoot 'install_check_files.py'

$Work = Join-Path $env:RUNNER_TEMP 'sethlans-install-ci'
$AnswersDir = Join-Path $Work 'answers'
$DataDir = Join-Path $Work 'data'
$DecoyDir = Join-Path $Work 'decoy-settings'
$GoodAnswers = Join-Path $AnswersDir 'manager_worker.ini'
$BadAnswers = Join-Path $AnswersDir 'bad_host.ini'
$AdminPasswordFile = Join-Path $AnswersDir 'admin_password'
$WorkerPasswordFile = Join-Path $AnswersDir 'worker_password'
$HashesFile = Join-Path $Work 'answers-sha256.json'

$AdminUser = 'ci-admin'
$ManagerPort = 8080
$WorkerPagePort = 8081
$DiscoveryPort = 8082

$InstDir = Join-Path $env:ProgramFiles 'Sethlans'
# The uninstall key in both registry views. The NSIS installer is a 32-bit program and
# sethlans.nsi has no SetRegView 64, so its HKLM writes land in the 32-bit view
# (WOW6432Node); the checks require it there and nowhere else.
$UninstallKeys = [ordered]@{
    '32-bit (WOW6432Node)' = 'HKLM:\Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Sethlans'
    '64-bit' = 'HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Sethlans'
}
$ProductUninstallView = '32-bit (WOW6432Node)'
$SettingsDir = Join-Path $env:LOCALAPPDATA 'Sethlans'
$SettingsIni = Join-Path $SettingsDir 'sethlans.ini'
$SetupLog = Join-Path $SettingsDir 'logs\unattended-setup.log'
$LauncherExe = Join-Path $InstDir 'bin\launcher\run_launcher.exe'
$InstalledWorkerExe = Join-Path $InstDir 'bin\worker\run_worker.exe'

# The three FR-IN-2 rules: display name, program and protocol, as sethlans.nsi adds them.
$SethlansRules = @(
    @{ Name = 'Sethlans Manager (Caddy)'; Program = (Join-Path $InstDir 'bin\launcher\_internal\caddy.exe'); Protocol = 'TCP'; LocalPort = 'Any' },
    @{ Name = 'Sethlans Discovery (UDP 8082)'; Program = $InstalledWorkerExe; Protocol = 'UDP'; LocalPort = "$DiscoveryPort" },
    @{ Name = 'Sethlans Worker Page (Caddy)'; Program = (Join-Path $InstDir 'bin\worker\_internal\caddy.exe'); Protocol = 'TCP'; LocalPort = 'Any' }
)
$BlockRuleName = 'Sethlans CI leftover block rule'

function Fail([string]$Message) {
    Write-Host "::error::$Message"
    throw "INSTALL CHECK FAILED: $Message"
}

function Write-Pass([string]$Message) {
    Write-Host "PASS: $Message"
}

# No SETHLANS_* variable may steer the installer, launcher or uninstaller (each check sets what it needs).
function Clear-SethlansEnv {
    Get-ChildItem env: | Where-Object { $_.Name -like 'SETHLANS_*' } | ForEach-Object { Remove-Item "env:$($_.Name)" }
}

# The registry views (names from $UninstallKeys) that hold a Sethlans uninstall key.
function Get-UninstallKeyViews {
    return , @($UninstallKeys.Keys | Where-Object { Test-Path -LiteralPath $UninstallKeys[$_] })
}

# No uninstall key in either view; $When names the moment for the message.
function Assert-NoUninstallKey([string]$When) {
    $views = Get-UninstallKeyViews
    if ($views.Count -ne 0) {
        Fail "$When left the uninstall key in the $($views -join ' and ') view: $(($views | ForEach-Object { $UninstallKeys[$_] }) -join ', ')"
    }
}

# The uninstall key in exactly the product's view, with an UninstallString; returns that string.
function Assert-UninstallKey {
    $views = Get-UninstallKeyViews
    Write-Host "Uninstall key found in: $(if ($views.Count) { $views -join ', ' } else { 'no view' })"
    if ($views.Count -ne 1 -or $views[0] -ne $ProductUninstallView) {
        Fail "expected the uninstall key only in the $ProductUninstallView view ($($UninstallKeys[$ProductUninstallView])), found it in: $(if ($views.Count) { $views -join ', ' } else { 'no view' })"
    }
    $key = $UninstallKeys[$ProductUninstallView]
    $item = Get-ItemProperty -LiteralPath $key -ErrorAction SilentlyContinue
    if ($null -eq $item -or -not ($item.PSObject.Properties.Name -contains 'UninstallString') -or -not $item.UninstallString) {
        Fail "the uninstall key $key has no UninstallString value"
    }
    Write-Pass "uninstall key in the $ProductUninstallView view: UninstallString = $($item.UninstallString)"
    return $item.UninstallString
}

# The per-user start-at-login entry (FR-AL-4): HKCU Run value 'Sethlans', or $null when it is not there.
$LoginRunKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
function Get-LoginRunValue {
    try { return [string](Get-ItemPropertyValue -LiteralPath $LoginRunKey -Name 'Sethlans' -ErrorAction Stop) } catch { return $null }
}

# The Windows graphics timeout (issue #729): the two values, and where the installer remembers what
# they were (64-bit view). Part 1 presets TdrDelay = 5 and no TdrDdiDelay; part 3 checks they are back.
$GraphicsTimeoutKey = 'HKLM:\SYSTEM\CurrentControlSet\Control\GraphicsDrivers'
$GraphicsTimeoutMemoryKey = 'HKLM:\SOFTWARE\Sethlans\GraphicsTimeout'

# A registry value as '<kind>:<data>', or 'not set' when the key or the value is not there.
function Get-RegValueText([string]$Key, [string]$Name) {
    $item = Get-Item -LiteralPath $Key -ErrorAction SilentlyContinue
    if ($null -eq $item -or $item.GetValueNames() -notcontains $Name) { return 'not set' }
    return "$($item.GetValueKind($Name)):$($item.GetValue($Name))"
}

# Both timeout values and both remembered originals must be as given.
function Assert-GraphicsTimeout([string]$When, [string]$Delay, [string]$DdiDelay, [string]$OldDelay, [string]$OldDdiDelay) {
    $checks = @(
        @($GraphicsTimeoutKey, 'TdrDelay', $Delay), @($GraphicsTimeoutKey, 'TdrDdiDelay', $DdiDelay),
        @($GraphicsTimeoutMemoryKey, 'TdrDelay', $OldDelay), @($GraphicsTimeoutMemoryKey, 'TdrDdiDelay', $OldDdiDelay)
    )
    foreach ($check in $checks) {
        $found = Get-RegValueText $check[0] $check[1]
        if ($found -ne $check[2]) { Fail "$When`: $($check[0]) $($check[1]) is [$found], expected [$($check[2])]" }
    }
    Write-Pass "$When`: TdrDelay [$Delay], TdrDdiDelay [$DdiDelay], remembered [$OldDelay] and [$OldDdiDelay]"
}

function Get-Sha256([string]$Path) {
    (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
}

# Start a program, wait at most $TimeoutSec, return its exit code. On timeout its process tree is ended.
function Invoke-Program([string]$FilePath, [string]$Arguments, [int]$TimeoutSec, [string]$What) {
    Write-Host "Running $What`: `"$FilePath`" $Arguments"
    $proc = Start-Process -FilePath $FilePath -ArgumentList $Arguments -PassThru -WindowStyle Hidden
    $null = $proc.Handle  # keep the handle, so ExitCode is still readable after the exit
    if (-not $proc.WaitForExit($TimeoutSec * 1000)) {
        & "$env:SystemRoot\System32\taskkill.exe" /PID $proc.Id /T /F | Out-Host
        Fail "$What did not finish within $TimeoutSec s"
    }
    $proc.WaitForExit()
    Write-Host "$What exited $($proc.ExitCode)"
    return $proc.ExitCode
}

# The value of [Section] Key in an INI file, or $null.
function Get-IniValue([string]$Path, [string]$Section, [string]$Key) {
    $current = ''
    foreach ($line in Get-Content -LiteralPath $Path) {
        $text = $line.Trim()
        if ($text -match '^\[(.+)\]$') { $current = $Matches[1].Trim(); continue }
        if ($current -ieq $Section -and $text -match '^([^=:]+)[=:](.*)$' -and $Matches[1].Trim() -ieq $Key) {
            return $Matches[2].Trim()
        }
    }
    return $null
}

# The setup mode when sethlans.ini is finished (shared.settings_file.setup_finished), else ''.
function Get-SetupFinished([string]$Ini) {
    if (-not (Test-Path -LiteralPath $Ini)) { return '' }
    $mode = & python $FilesHelper finished $Ini 2>$null
    if ($LASTEXITCODE -ne 0) { return '' }
    return "$mode".Trim()
}

function Test-SamePath([string]$A, [string]$B) {
    $left = [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($A)).TrimEnd('\')
    $right = [IO.Path]::GetFullPath([Environment]::ExpandEnvironmentVariables($B)).TrimEnd('\')
    return $left -ieq $right
}

# Every firewall rule tied to one of the three Sethlans programs (any name, any action).
function Get-RulesOnSethlansPrograms {
    $programs = $SethlansRules | ForEach-Object { $_.Program }
    $found = @()
    foreach ($filter in Get-NetFirewallApplicationFilter -All) {
        if (-not $filter.Program -or $filter.Program -eq 'Any') { continue }
        $match = $programs | Where-Object { Test-SamePath $_ $filter.Program }
        if ($match) {
            $rule = $filter | Get-NetFirewallRule
            if ($null -eq $rule) { Fail "no firewall rule found for the application filter on $($filter.Program)" }
            $found += [pscustomobject]@{
                DisplayName = $rule.DisplayName; Action = "$($rule.Action)"; Direction = "$($rule.Direction)"
                Enabled = "$($rule.Enabled)"; Profile = "$($rule.Profile)"; Program = $filter.Program; Rule = $rule
            }
        }
    }
    return , $found
}

function Get-RulesNamed([string]$Name) {
    return , @(Get-NetFirewallRule -DisplayName $Name -ErrorAction SilentlyContinue)
}

# Print the Sethlans logs of the runner account (they never hold a secret), for a failed check.
function Show-SethlansLogs {
    foreach ($folder in @((Join-Path $SettingsDir 'logs'), (Join-Path $DataDir 'manager\logs'), (Join-Path $DataDir 'worker\logs'))) {
        if (-not (Test-Path -LiteralPath $folder)) { continue }
        foreach ($log in Get-ChildItem -LiteralPath $folder -File -Filter '*.log' -ErrorAction SilentlyContinue) {
            Write-Host "--- $($log.FullName) (last 150 lines) ---"
            Get-Content -LiteralPath $log.FullName -Tail 150 | Out-Host
        }
    }
}

# The processes running from the install folder's bin\.
function Get-InstalledProcesses {
    $bin = (Join-Path $InstDir 'bin') + '\'
    return , @(Get-Process | Where-Object { $_.Path -and $_.Path.StartsWith($bin, [StringComparison]::OrdinalIgnoreCase) })
}
