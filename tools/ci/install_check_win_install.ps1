# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

<#
.SYNOPSIS
    Real-install CI check, part 1 of 3: refusals and the silent install (FR-IN-1, FR-IN-2, issue #729).

.DESCRIPTION
    CI runners only (see install_check_win_common.ps1). In order:
      1. Owner-only answers files (FR-UA-3): a good manager_worker one and
         one with a bad [server] host; the secrets in owner-only *_file files.
      2. A Block rule on the lower-cased path of the manager's Caddy, as
         Windows makes when someone dismisses a firewall prompt.
      3. SYSTEM refusal: the installer run as SYSTEM through a one-off
         scheduled task exits 2 and installs nothing (the Block rule stays).
      4. Bad answers: exit 1; the program is installed, the Block rule is
         gone (netsh program= matches case-insensitively), setup is not
         finished.
      5. Good answers: exit 0; unattended-setup.log reports the save,
         sethlans.ini [setup] has completed_at, the answers file is
         unchanged, the start-at-login Run value is the quoted installed
         program with --no-browser, and the firewall holds exactly the three Sethlans
         rules, inbound allow, private and domain only.
      6. The graphics timeout (issue #729), on the same installs: TdrDelay is
         preset to 5 and TdrDdiDelay removed; the bad-answers install, without
         the switch, leaves both alone; the good one, with
         /GRAPHICS_TIMEOUT=1, sets both to 60 with the same exit code. Before
         one more install over it with the switch, the remembered 5 is
         written as "05", which only an upgrade that kept it leaves so, and
         TdrDdiDelay is made a QWORD, which the installer must leave alone.
         Both are then put back for part 3.

.PARAMETER Installer
    The NSIS installer built by this job (an absolute path without spaces
    is used for the SYSTEM task).
#>
param(
    [Parameter(Mandatory = $true)][string]$Installer
)

. (Join-Path $PSScriptRoot 'install_check_win_common.ps1')

$SystemTask = 'SethlansCiSystemRefusal'
$InstallSeconds = 600
# The SYSTEM run stops in .onInit, before anything is copied, so it needs far less.
$SystemSeconds = 120

function New-Secret {
    'Ci-' + [Convert]::ToBase64String([Security.Cryptography.RandomNumberGenerator]::GetBytes(24))
}

function Write-OwnerOnlyFile([string]$Path, [string]$Text) {
    $Text | & python $FilesHelper file $Path
    if ($LASTEXITCODE -ne 0) { Fail "could not write the owner-only file $Path" }
}

function Get-AnswersText([string]$ServerHost) {
    @"
[setup]
mode = manager_worker

[paths]
data_dir = $DataDir

[server]
host = $ServerHost
port = $ManagerPort

[database]
engine = sqlite

[admin]
username = $AdminUser
email = $AdminUser@example.com
password_file = $AdminPasswordFile

[worker]
compute = cpu
cards = none
ui_password_file = $WorkerPasswordFile

[launcher]
start_at_login = true
"@
}

function Initialize-Answers {
    foreach ($path in @($InstDir, $SettingsDir, $Work)) {
        if (Test-Path -LiteralPath $path) { Fail "$path already exists; the check needs a fresh runner" }
    }
    foreach ($folder in @($Work, $AnswersDir)) {
        & python $FilesHelper dir $folder
        if ($LASTEXITCODE -ne 0) { Fail "could not make the owner-only folder $folder" }
    }
    Write-OwnerOnlyFile $AdminPasswordFile (New-Secret)
    Write-OwnerOnlyFile $WorkerPasswordFile (New-Secret)
    Write-OwnerOnlyFile $GoodAnswers (Get-AnswersText '0.0.0.0')
    # 203.0.113.7 is a documentation address (RFC 5737), never one of this machine's.
    Write-OwnerOnlyFile $BadAnswers (Get-AnswersText '203.0.113.7')
    @{ good = (Get-Sha256 $GoodAnswers); bad = (Get-Sha256 $BadAnswers) } | ConvertTo-Json | Set-Content -LiteralPath $HashesFile
    Write-Pass "owner-only answers files in $AnswersDir"
}

function Add-BlockRule {
    $program = $SethlansRules[0].Program.ToLowerInvariant()
    & "$env:SystemRoot\System32\netsh.exe" advfirewall firewall add rule "name=$BlockRuleName" dir=in action=block protocol=TCP "program=$program" | Out-Host
    if ($LASTEXITCODE -ne 0 -or (Get-RulesNamed $BlockRuleName).Count -ne 1) { Fail "could not add the Block rule on $program" }
    Write-Pass "Block rule added on $program"
}

# The installer as SYSTEM, through a one-off scheduled task; returns the task's last result (the exit code).
function Invoke-AsSystem([string]$Arguments) {
    $command = "$Installer $Arguments"
    & "$env:SystemRoot\System32\schtasks.exe" /Create /TN $SystemTask /RU SYSTEM /RL HIGHEST /SC ONCE /ST 23:59 /TR $command /F | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "schtasks /Create failed ($LASTEXITCODE)" }
    try {
        $before = (Get-ScheduledTaskInfo -TaskName $SystemTask).LastRunTime
        & "$env:SystemRoot\System32\schtasks.exe" /Run /TN $SystemTask | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "schtasks /Run failed ($LASTEXITCODE)" }
        $deadline = (Get-Date).AddSeconds($SystemSeconds)
        while ($true) {
            Start-Sleep -Seconds 2
            $state = "$((Get-ScheduledTask -TaskName $SystemTask).State)"
            $info = Get-ScheduledTaskInfo -TaskName $SystemTask
            # 267009 (0x41301): still running; 267011 (0x41303): not run yet.
            if ($state -ne 'Running' -and $info.LastRunTime -ne $before -and $info.LastTaskResult -notin 267009, 267011) {
                # [long]: the result can be an HRESULT such as 0x80070002, too big for [int].
                $result = [long]$info.LastTaskResult
                Write-Host ("SYSTEM task finished: last result {0} (0x{0:X8})" -f $result)
                return $result
            }
            if ((Get-Date) -gt $deadline) { Fail "the installer run as SYSTEM did not finish within $SystemSeconds s" }
        }
    } finally {
        & "$env:SystemRoot\System32\schtasks.exe" /Delete /TN $SystemTask /F | Out-Host
    }
}

function Set-GraphicsTimeoutPreset {
    Set-ItemProperty -LiteralPath $GraphicsTimeoutKey -Name 'TdrDelay' -Type DWord -Value 5
    if ((Get-RegValueText $GraphicsTimeoutKey 'TdrDdiDelay') -ne 'not set') {
        Remove-ItemProperty -LiteralPath $GraphicsTimeoutKey -Name 'TdrDdiDelay'
    }
    Assert-GraphicsTimeout 'preset' 'DWord:5' 'not set' 'not set' 'not set'
}

function Test-SystemRefusal {
    $code = Invoke-AsSystem "/S /SETUP_FILE=$GoodAnswers"
    if ($code -ne 2) { Fail ("the installer run as SYSTEM with /SETUP_FILE exited {0} (0x{0:X8}), expected 2" -f $code) }
    if (Test-Path -LiteralPath $InstDir) { Fail "the SYSTEM refusal left $InstDir" }
    Assert-NoUninstallKey 'the SYSTEM refusal'
    $systemSettings = Join-Path $env:SystemRoot 'System32\config\systemprofile\AppData\Local\Sethlans'
    if (Test-Path -LiteralPath $systemSettings) { Fail "the SYSTEM refusal made $systemSettings" }
    if ((Get-RulesNamed $BlockRuleName).Count -ne 1) { Fail 'the SYSTEM refusal changed the firewall (the Block rule is gone)' }
    Write-Pass 'SYSTEM refused: exit 2, nothing installed, firewall untouched'
}

function Test-BadAnswers {
    $code = Invoke-Program $Installer "/S /SETUP_FILE=$BadAnswers" $InstallSeconds 'installer (bad answers)'
    if ($code -ne 1) { Show-SethlansLogs; Fail "the installer with a bad [server] host exited $code, expected 1" }
    if (-not (Test-Path -LiteralPath $LauncherExe)) { Fail "after a failed setup the program should stay installed; $LauncherExe is missing" }
    if ((Get-RulesNamed $BlockRuleName).Count -ne 0) { Fail "the install left the Block rule on the lower-cased manager Caddy path (netsh program= match)" }
    $blocks = @((Get-RulesOnSethlansPrograms) | Where-Object { $_.Action -ne 'Allow' })
    if ($blocks.Count -ne 0) { Fail "Block rules left on Sethlans programs: $($blocks.DisplayName -join ', ')" }
    $mode = Get-SetupFinished $SettingsIni
    if ($mode) { Fail "bad answers finished setup (mode $mode)" }
    # setup_mode/validate.py's refusal of a [server] host that is not this machine's, then the summary line.
    foreach ($line in 'Choose 0.0.0.0, 127.0.0.1 or an address of this machine.', 'not saved') {
        if (-not (Test-Path -LiteralPath $SetupLog) -or -not (Select-String -LiteralPath $SetupLog -SimpleMatch $line -Quiet)) {
            Show-SethlansLogs; Fail "$SetupLog does not report the refused [server] host ('$line')"
        }
    }
    Write-Pass 'bad answers: exit 1, installed, Block rule removed, setup not finished'
    Assert-GraphicsTimeout 'install without /GRAPHICS_TIMEOUT' 'DWord:5' 'not set' 'not set' 'not set'
}

function Test-SethlansRules {
    $rules = Get-RulesOnSethlansPrograms
    if ($rules.Count -ne $SethlansRules.Count) {
        $rules | Format-Table DisplayName, Action, Direction, Profile, Program -AutoSize | Out-Host
        Fail "expected exactly $($SethlansRules.Count) firewall rules on the Sethlans programs, found $($rules.Count)"
    }
    foreach ($want in $SethlansRules) {
        $named = @($rules | Where-Object { $_.DisplayName -eq $want.Name })
        if ($named.Count -ne 1) { Fail "expected one rule '$($want.Name)', found $($named.Count)" }
        $rule = $named[0]
        if (-not (Test-SamePath $rule.Program $want.Program)) { Fail "'$($want.Name)' is on $($rule.Program), expected $($want.Program)" }
        if ($rule.Action -ne 'Allow' -or $rule.Direction -ne 'Inbound' -or $rule.Enabled -ne 'True') {
            Fail "'$($want.Name)' is $($rule.Direction) $($rule.Action) enabled=$($rule.Enabled), expected an enabled inbound allow rule"
        }
        # NetSecurity profile flags: Domain 1, Private 2, Public 4.
        if ([int]$rule.Rule.Profile -ne 3) { Fail "'$($want.Name)' profile is $($rule.Profile), expected Domain, Private only" }
        $ports = $rule.Rule | Get-NetFirewallPortFilter
        if ($null -eq $ports) { Fail "'$($want.Name)' has no port filter" }
        if ("$($ports.Protocol)" -ne $want.Protocol -or "$($ports.LocalPort)" -ne $want.LocalPort) {
            Fail "'$($want.Name)' is $($ports.Protocol) port $($ports.LocalPort), expected $($want.Protocol) port $($want.LocalPort)"
        }
    }
    Write-Pass 'firewall: the three Sethlans rules, inbound allow, private and domain only'
}

# FR-AL-2, FR-AL-4: the saved setup (start_at_login = true, no SETHLANS_* variable set) wrote the
# HKCU Run value: the quoted installed program and --no-browser.
function Test-LoginEntry {
    $value = Get-LoginRunValue
    if (-not $value) { Fail "the install wrote no HKCU Run value 'Sethlans' (start at login was on in the answers)" }
    $want = "`"$LauncherExe`" --no-browser"
    if ($value -ine $want) { Fail "the HKCU Run value 'Sethlans' is [$value], expected [$want]" }
    Write-Pass "start at login: HKCU Run value 'Sethlans' = $value"
}

function Test-GoodInstall {
    $code = Invoke-Program $Installer "/S /GRAPHICS_TIMEOUT=1 /SETUP_FILE=$GoodAnswers" $InstallSeconds 'installer (good answers)'
    if ($code -ne 0) { Show-SethlansLogs; Fail "the silent install with good answers exited $code, expected 0" }
    if (-not (Select-String -LiteralPath $SetupLog -SimpleMatch 'saved (mode manager_worker)' -Quiet)) {
        Show-SethlansLogs; Fail "$SetupLog does not report the save"
    }
    $mode = Get-SetupFinished $SettingsIni
    if ($mode -ne 'manager_worker') { Fail "sethlans.ini setup is '$mode', expected finished as manager_worker" }
    if (-not (Get-IniValue $SettingsIni 'setup' 'completed_at')) { Fail "sethlans.ini [setup] has no completed_at" }
    $hashes = Get-Content -LiteralPath $HashesFile -Raw | ConvertFrom-Json
    if ((Get-Sha256 $GoodAnswers) -ne $hashes.good -or (Get-Sha256 $BadAnswers) -ne $hashes.bad) { Fail 'an answers file was changed' }
    # Part 3 checks these are gone; make sure they were there.
    $null = Assert-UninstallKey
    if (-not (Test-Path -LiteralPath (Join-Path $InstDir 'uninstall.exe'))) { Fail "the install wrote no $InstDir\uninstall.exe" }
    Write-Pass 'good answers: exit 0, the save logged, sethlans.ini finished, answers files unchanged'
    Test-LoginEntry
    Test-SethlansRules
    Assert-GraphicsTimeout 'install with /GRAPHICS_TIMEOUT=1' 'DWord:60' 'DWord:60' 'String:5' 'String:not set'
}

# Issue #729: the upgrade must keep the setting and its memory, not restore it and raise it again (that would
# write "5" where "05" was), and a value that is not a DWORD is somebody else's.
function Test-InstallAgain {
    Set-ItemProperty -LiteralPath $GraphicsTimeoutMemoryKey -Name 'TdrDelay' -Type String -Value '05'
    Set-ItemProperty -LiteralPath $GraphicsTimeoutKey -Name 'TdrDdiDelay' -Type QWord -Value 30
    Assert-GraphicsTimeout 'before the second install' 'DWord:60' 'QWord:30' 'String:05' 'String:not set'
    $code = Invoke-Program $Installer '/S /GRAPHICS_TIMEOUT=1' $InstallSeconds 'installer (again)'
    if ($code -ne 0) { Fail "the second install with /GRAPHICS_TIMEOUT=1 exited $code, expected 0" }
    Assert-GraphicsTimeout 'second install with /GRAPHICS_TIMEOUT=1' 'DWord:60' 'QWord:30' 'String:05' 'String:not set'
    Set-ItemProperty -LiteralPath $GraphicsTimeoutMemoryKey -Name 'TdrDelay' -Type String -Value '5'
    Set-ItemProperty -LiteralPath $GraphicsTimeoutKey -Name 'TdrDdiDelay' -Type DWord -Value 60
    Assert-GraphicsTimeout 'put back for the uninstall' 'DWord:60' 'DWord:60' 'String:5' 'String:not set'
}

$Installer = (Resolve-Path -LiteralPath $Installer).Path
if ($Installer.Contains(' ')) { Fail "the installer path must have no spaces for the SYSTEM task: $Installer" }
Clear-SethlansEnv
Initialize-Answers
Add-BlockRule
Set-GraphicsTimeoutPreset
Test-SystemRefusal
Test-BadAnswers
Test-GoodInstall
Test-InstallAgain
Write-Host 'Install check part 1 passed.'
exit 0
