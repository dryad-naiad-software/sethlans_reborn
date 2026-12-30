# SPDX-FileCopyrightText: 2025 Dryad and Naiad Software LLC
#
# SPDX-License-Identifier: GPL-2.0-or-later

<#
.SYNOPSIS
    Real-install CI check, part 2 of 3: the installed launcher runs (FR-IN-2).

.DESCRIPTION
    CI runners only (see install_check_win_common.ps1), after part 1.
      1. Starts the installed run_launcher.exe --no-browser as the runner
         account. GitHub's Windows runners run every step with the full
         administrator token (there is no split token to drop), so this
         start is elevated; the unelevated start is a by-hand check.
      2. Waits for https://127.0.0.1:8080/api/health/ through the manager's
         Caddy (self-signed: certificate checks are skipped for these
         loopback probes only) and for the worker page on 8081.
      3. The admin from the answers file logs in (POST /api/auth/login/);
         a wrong password is refused with 401.
      4. FFmpeg (#835): the installed manager uses the one that came with
         it and downloaded none; that file, as installed, makes every
         video preset (install_check_ffmpeg.py).
      5. Listener owners: the processes listening on manager TCP 8080 and
         worker TCP 8081, and the one bound to UDP 8082 while the installed
         run_worker.exe --setup-discover listens, are exactly the programs
         of the matching Sethlans firewall rules.
      6. Stops the launcher by its own PID tree and checks that nothing
         runs from the install folder any more.
#>

. (Join-Path $PSScriptRoot 'install_check_win_common.ps1')

$ReadySeconds = 240
$DiscoverSeconds = 15  # the most --setup-discover accepts
$StopSeconds = 30
$Base = "https://127.0.0.1:$ManagerPort"

function Wait-Until([scriptblock]$Ready, [int]$Seconds, [string]$What, $Proc) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (& $Ready) { return }
        if ($Proc -and $Proc.HasExited) { Show-SethlansLogs; Fail "the launcher exited ($($Proc.ExitCode)) while waiting for $What" }
        Start-Sleep -Seconds 2
    }
    Show-SethlansLogs
    Fail "$What was not ready within $Seconds s"
}

function Test-Health {
    try {
        $r = Invoke-WebRequest -Uri "$Base/api/health/" -SkipCertificateCheck -TimeoutSec 5 -ErrorAction Stop
        return $r.StatusCode -eq 200
    } catch { return $false }
}

# The owning processes of the listening TCP sockets on $Port (a listener has remote port 0).
function Get-TcpListenerOwners([int]$Port) {
    $rows = @(Get-NetTCPConnection -LocalPort $Port -ErrorAction SilentlyContinue | Where-Object { $_.RemotePort -eq 0 })
    return , @($rows | ForEach-Object { $_.OwningProcess } | Sort-Object -Unique)
}

function Get-UdpOwners([int]$Port) {
    return , @(Get-NetUDPEndpoint -LocalPort $Port -ErrorAction SilentlyContinue | ForEach-Object { $_.OwningProcess } | Sort-Object -Unique)
}

function Assert-Owners([int[]]$Owners, [hashtable]$Rule, [string]$Listener) {
    if ($Owners.Count -eq 0) { Fail "nothing is listening on $Listener" }
    foreach ($id in $Owners) {
        $owner = Get-Process -Id $id -ErrorAction SilentlyContinue
        $path = if ($null -ne $owner) { $owner.Path } else { $null }
        if (-not $path -or -not (Test-SamePath $path $Rule.Program)) {
            Fail "$Listener is owned by PID $id ($path), not by $($Rule.Program), the program of '$($Rule.Name)'"
        }
    }
    Write-Pass "$Listener is owned by $($Rule.Program) ('$($Rule.Name)')"
}

function Test-Login([string]$Password) {
    $body = @{ username = $AdminUser; password = $Password } | ConvertTo-Json -Compress
    try {
        # The sign in is CSRF-checked: the cookie from GET /api/auth/csrf/ goes back as the X-CSRFToken header.
        $session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
        Invoke-WebRequest -Uri "$Base/api/auth/csrf/" -WebSession $session -SkipCertificateCheck -TimeoutSec 15 `
            -ErrorAction Stop | Out-Null
        $token = $session.Cookies.GetCookies([Uri]$Base)['csrftoken'].Value
        $r = Invoke-WebRequest -Uri "$Base/api/auth/login/" -Method Post -ContentType 'application/json' -Body $body `
            -WebSession $session -Headers @{ 'X-CSRFToken' = $token; 'Origin' = $Base; 'Referer' = "$Base/" } `
            -SkipCertificateCheck -TimeoutSec 15 -ErrorAction Stop
        return @{ Status = [int]$r.StatusCode; Body = $r.Content }
    } catch {
        $exception = $_.Exception
        $response = if ($exception.PSObject.Properties.Name -contains 'Response') { $exception.Response } else { $null }
        if ($null -eq $response) { Fail "the login request failed: $($exception.Message)" }
        return @{ Status = [int]$response.StatusCode; Body = '' }
    }
}

function Test-AdminLogin {
    $password = (Get-Content -LiteralPath $AdminPasswordFile -Raw).TrimEnd("`r", "`n")
    $good = Test-Login $password
    $answer = if ($good.Status -eq 200) { $good.Body | ConvertFrom-Json -ErrorAction SilentlyContinue } else { $null }
    $username = if ($null -ne $answer -and $answer.PSObject.Properties.Name -contains 'username') { $answer.username } else { '' }
    if ($good.Status -ne 200 -or $username -ne $AdminUser) {
        Fail "the admin login answered $($good.Status), expected 200 with username $AdminUser"
    }
    $bad = Test-Login ($password + 'x')
    if ($bad.Status -ne 401) { Fail "a wrong admin password answered $($bad.Status), expected 401" }
    Write-Pass 'the admin from the answers file logs in; a wrong password is refused'
}

# The FFmpeg that came with the installer (#835).
function Test-FFmpeg {
    & python (Join-Path $PSScriptRoot 'install_check_ffmpeg.py') --url $Base --username $AdminUser `
        --password-file $AdminPasswordFile --bundle (Join-Path $InstDir 'bin\manager') `
        --manager-data (Join-Path $DataDir 'manager') | Out-Host
    if ($LASTEXITCODE -ne 0) { Show-SethlansLogs; Fail 'the installed FFmpeg check failed (see above)' }
    Write-Pass 'the installed manager uses the FFmpeg that came with it; it makes every video preset'
}

# UDP 8082 is bound only while the worker listens for managers (setup discovery), so run that from the install.
function Test-DiscoveryOwner {
    $request = Join-Path $Work 'discover-request.json'
    $output = Join-Path $Work 'discover-stdout.json'
    Set-Content -LiteralPath $request -Value "{`"seconds`": $DiscoverSeconds}" -NoNewline
    $proc = Start-Process -FilePath $InstalledWorkerExe -ArgumentList '--setup-discover' -PassThru -WindowStyle Hidden `
        -RedirectStandardInput $request -RedirectStandardOutput $output -RedirectStandardError (Join-Path $Work 'discover-stderr.log')
    $null = $proc.Handle
    try {
        # The listen window starts only once the frozen worker is up, so poll until it exits
        # (or the window plus a cold start has passed), not just for the window itself.
        $owners = @()
        $deadline = (Get-Date).AddSeconds($DiscoverSeconds + 30)
        while ($owners.Count -eq 0 -and (Get-Date) -lt $deadline -and -not $proc.HasExited) {
            Start-Sleep -Milliseconds 300
            $owners = Get-UdpOwners $DiscoveryPort
        }
        Assert-Owners $owners $SethlansRules[1] "UDP $DiscoveryPort"
        if (-not $proc.WaitForExit(($DiscoverSeconds + 30) * 1000)) { Fail '--setup-discover did not finish' }
        if ($proc.ExitCode -ne 0) { Fail "--setup-discover exited $($proc.ExitCode)" }
    } finally {
        if (-not $proc.HasExited) { & "$env:SystemRoot\System32\taskkill.exe" /PID $proc.Id /T /F | Out-Host }
    }
}

function Stop-Launcher($Proc) {
    & "$env:SystemRoot\System32\taskkill.exe" /PID $Proc.Id /T /F | Out-Host
    $deadline = (Get-Date).AddSeconds($StopSeconds)
    while ((Get-InstalledProcesses).Count -gt 0 -and (Get-Date) -lt $deadline) { Start-Sleep -Seconds 1 }
    $left = Get-InstalledProcesses
    if ($left.Count -gt 0) {
        $left | Format-Table Id, Path -AutoSize | Out-Host
        Fail "processes still run from $InstDir after stopping the launcher's PID tree"
    }
    Write-Pass "the launcher's PID tree is stopped; nothing runs from $InstDir"
}

Clear-SethlansEnv
$elevated = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
Write-Host "Starting $LauncherExe --no-browser as $env:USERNAME (elevated: $elevated)"
$launcher = Start-Process -FilePath $LauncherExe -ArgumentList '--no-browser' -PassThru -WindowStyle Hidden `
    -RedirectStandardOutput (Join-Path $Work 'launcher-stdout.log') -RedirectStandardError (Join-Path $Work 'launcher-stderr.log')
$null = $launcher.Handle
try {
    Wait-Until { Test-Health } $ReadySeconds 'the manager health check' $launcher
    Write-Pass "$Base/api/health/ answers 200"
    Wait-Until { (Get-TcpListenerOwners $WorkerPagePort).Count -gt 0 } $ReadySeconds "the worker page on $WorkerPagePort" $launcher
    Test-AdminLogin
    Test-FFmpeg
    Assert-Owners (Get-TcpListenerOwners $ManagerPort) $SethlansRules[0] "TCP $ManagerPort"
    Assert-Owners (Get-TcpListenerOwners $WorkerPagePort) $SethlansRules[2] "TCP $WorkerPagePort"
    Test-DiscoveryOwner
} catch {
    foreach ($name in 'launcher-stdout.log', 'launcher-stderr.log') {
        $log = Join-Path $Work $name
        if (Test-Path -LiteralPath $log) { Write-Host "--- $name ---"; Get-Content -LiteralPath $log -Tail 100 | Out-Host }
    }
    throw
} finally {
    Stop-Launcher $launcher
}
Write-Host 'Install check part 2 passed.'
exit 0
