# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

<#
.SYNOPSIS
    Real-install CI check, part 3 of 3: silent uninstall with data removal (FR-IN-2, FR-IN-5).

.DESCRIPTION
    CI runners only (see install_check_win_common.ps1), after part 2.
      1. A foreign file goes into the data folder, and a decoy settings
         folder (holding a sethlans.ini and a log) is named by
         SETHLANS_SETTINGS_DIR and SETHLANS_SETTINGS_FILE in the
         uninstaller's environment, together with SETHLANS_LOGIN_START=skip, so
         the launcher's data removal leaves the start-at-login Run value and
         the uninstaller's own removal is what the check tests.
      2. A copy of uninstall.exe runs /S /REMOVE_DATA=1 _?=<install folder>,
         so it runs in place and its exit code is real (a data removal
         that leaves foreign files is reported, not an uninstall failure:
         exit 0).
      3. The foreign file and its folder stay; the data folder's manager\
         and worker\ and the runner account's settings folder are gone; the
         decoy is untouched; no firewall rule is left on the Sethlans
         programs or under their names; Program Files\Sethlans, the
         uninstall key and the HKCU Run value 'Sethlans' are gone (FR-AL-7).
      4. The graphics timeout is what part 1 preset, TdrDelay 5 and no
         TdrDdiDelay, and the installer's memory of it is gone (issue #729).
#>

. (Join-Path $PSScriptRoot 'install_check_win_common.ps1')

$UninstallSeconds = 300
$ForeignFile = Join-Path $DataDir 'not-sethlans.txt'
$DecoyIni = Join-Path $DecoyDir 'sethlans.ini'
$DecoyLog = Join-Path $DecoyDir 'logs\decoy.log'

function Initialize-Leftovers {
    foreach ($path in @((Join-Path $DataDir 'manager'), (Join-Path $DataDir 'worker'), $SettingsIni)) {
        if (-not (Test-Path -LiteralPath $path)) { Fail "$path is missing before the uninstall; nothing to check the removal against" }
    }
    if (-not (Get-LoginRunValue)) { Fail "the HKCU Run value 'Sethlans' is missing before the uninstall; nothing to check its removal against" }
    Set-Content -LiteralPath $ForeignFile -Value 'A file Sethlans did not make; the uninstall must keep it.'
    New-Item -ItemType Directory -Force -Path (Split-Path $DecoyLog) | Out-Null
    Set-Content -LiteralPath $DecoyIni -Value "[setup]`r`nversion = 1`r`nmode = manager`r`ncompleted_at = 2025-01-01T00:00:00+00:00"
    Set-Content -LiteralPath $DecoyLog -Value 'decoy'
}

function Test-GraphicsTimeoutRestored {
    Assert-GraphicsTimeout 'uninstall' 'DWord:5' 'not set' 'not set' 'not set'
    $parent = Split-Path $GraphicsTimeoutMemoryKey
    if (Test-Path -LiteralPath $parent) { Fail "the uninstall left the registry key $parent" }
}

function Invoke-Uninstall {
    $original = Join-Path $InstDir 'uninstall.exe'
    if (-not (Test-Path -LiteralPath $original)) { Fail "$original is missing" }
    # Run a copy outside the install folder: uninstall.exe run from there would copy itself to %TEMP% and return at once.
    $copy = Join-Path $Work 'uninstall-copy.exe'
    Copy-Item -LiteralPath $original -Destination $copy
    $env:SETHLANS_SETTINGS_DIR = $DecoyDir
    $env:SETHLANS_SETTINGS_FILE = $DecoyIni
    # remove_data.nsh clears only the two settings variables before it runs the launcher, so this one reaches
    # the launcher's --remove-data, which then leaves the Run value to the uninstaller's own removal (FR-AL-7).
    $env:SETHLANS_LOGIN_START = 'skip'
    try {
        # _?= is NSIS's own: last, and never quoted, even with spaces.
        $code = Invoke-Program $copy "/S /REMOVE_DATA=1 _?=$InstDir" $UninstallSeconds 'uninstaller'
    } finally {
        Clear-SethlansEnv
    }
    if ($code -ne 0) { Fail "the silent uninstall with /REMOVE_DATA=1 exited $code, expected 0" }
}

function Test-DataRemoval {
    if (-not (Test-Path -LiteralPath $ForeignFile)) { Fail "the uninstall removed the foreign file $ForeignFile" }
    foreach ($name in 'manager', 'worker') {
        $path = Join-Path $DataDir $name
        if (Test-Path -LiteralPath $path) { Fail "the uninstall left $path" }
    }
    if (Test-Path -LiteralPath $SettingsDir) {
        Get-ChildItem -LiteralPath $SettingsDir -Recurse -Force | Select-Object -First 40 FullName | Out-Host
        Fail "the uninstall left the settings folder $SettingsDir"
    }
    foreach ($path in @($DecoyIni, $DecoyLog)) {
        if (-not (Test-Path -LiteralPath $path)) { Fail "the uninstall followed SETHLANS_SETTINGS_* and removed the decoy $path" }
    }
    Write-Pass 'data removal: Sethlans data and settings gone, the foreign file and the decoy kept'
}

function Test-ProgramRemoval {
    $rules = Get-RulesOnSethlansPrograms
    if ($rules.Count -ne 0) { Fail "firewall rules left on Sethlans programs: $($rules.DisplayName -join ', ')" }
    foreach ($want in $SethlansRules) {
        if ((Get-RulesNamed $want.Name).Count -ne 0) { Fail "the firewall rule '$($want.Name)' is left" }
    }
    if (Test-Path -LiteralPath $InstDir) {
        Get-ChildItem -LiteralPath $InstDir -Recurse -Force | Select-Object -First 40 FullName | Out-Host
        Fail "the uninstall left $InstDir"
    }
    Assert-NoUninstallKey 'the uninstall'
    $login = Get-LoginRunValue
    if ($login) { Fail "FR-AL-7: the uninstall left the HKCU Run value 'Sethlans' = $login" }
    Write-Pass 'program removal: no firewall rules, no install folder, no uninstall key, no start-at-login entry'
}

Clear-SethlansEnv
Initialize-Leftovers
Assert-GraphicsTimeout 'before the uninstall' 'DWord:60' 'DWord:60' 'String:5' 'String:not set'
Invoke-Uninstall
Test-DataRemoval
Test-ProgramRemoval
Test-GraphicsTimeoutRestored
Write-Host 'Install check part 3 passed.'
exit 0
