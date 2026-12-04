$script:MinDockerDesktopVersion = New-Object System.Version(4, 0, 0)
$script:ComposeInvocation = $null

function Get-MinDockerDesktopVersion {
    return $script:MinDockerDesktopVersion
}

function Get-WindowsSystemInfo {
    $os = $null
    $cs = $null
    $cpu = $null
    try {
        $os = Get-CimInstance -ClassName Win32_OperatingSystem -ErrorAction Stop
        $cs = Get-CimInstance -ClassName Win32_ComputerSystem -ErrorAction SilentlyContinue
        $cpu = Get-CimInstance -ClassName Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    catch {
        try {
            $os = Get-WmiObject -Class Win32_OperatingSystem -ErrorAction SilentlyContinue
            $cs = Get-WmiObject -Class Win32_ComputerSystem -ErrorAction SilentlyContinue
            $cpu = Get-WmiObject -Class Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
        }
        catch {
        }
    }

    $osVer = [System.Environment]::OSVersion.Version
    $major = [int]$osVer.Major
    $minor = [int]$osVer.Minor
    $build = [int]$osVer.Build

    if ($null -ne $os -and -not [string]::IsNullOrWhiteSpace($os.Version)) {
        try {
            $parsedVer = [Version]$os.Version
            $major = [int]$parsedVer.Major
            $minor = [int]$parsedVer.Minor
            if ($parsedVer.Build -gt 0) { $build = [int]$parsedVer.Build }
        }
        catch {
        }
    }
    if ($null -ne $os -and $os.BuildNumber) {
        $parsedBuild = 0
        if ([int]::TryParse([string]$os.BuildNumber, [ref]$parsedBuild) -and $parsedBuild -gt 0) {
            $build = $parsedBuild
        }
    }

    $productType = 1
    if ($null -ne $os -and $os.ProductType) {
        $productType = [int]$os.ProductType
    }

    $caption = if ($null -ne $os -and $os.Caption) { [string]$os.Caption } else { "Windows $major.$minor ($build)" }
    $virtEnabled = $null
    if ($null -ne $cpu -and $null -ne $cpu.VirtualizationFirmwareEnabled) {
        $virtEnabled = [bool]$cpu.VirtualizationFirmwareEnabled
    }
    $hypervisorPresent = $false
    if ($null -ne $cs -and $null -ne $cs.HypervisorPresent) {
        $hypervisorPresent = [bool]$cs.HypervisorPresent
    }

    return [PSCustomObject]@{
        Major             = $major
        Minor             = $minor
        Build             = $build
        ProductType       = $productType
        Is64Bit           = [Environment]::Is64BitOperatingSystem
        Caption           = $caption
        VirtEnabled       = $virtEnabled
        HypervisorPresent = $hypervisorPresent
    }
}

function Find-DockerDesktopExe {
    $candidates = New-Object System.Collections.Generic.List[string]
    foreach ($base in @($env:ProgramFiles, ${env:ProgramFiles(x86)}, $env:LocalAppData)) {
        if ([string]::IsNullOrWhiteSpace($base)) { continue }
        $candidates.Add((Join-Path $base "Docker\Docker\Docker Desktop.exe"))
        $candidates.Add((Join-Path $base "Docker\Docker Desktop.exe"))
    }
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) {
            return $candidate
        }
    }
    return $null
}

function Find-DockerComposeExe {
    $candidates = New-Object System.Collections.Generic.List[string]
    $cmd = Get-Command docker-compose -ErrorAction SilentlyContinue
    if ($null -ne $cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    foreach ($base in @(
        $env:ProgramFiles,
        ${env:ProgramFiles(x86)},
        $env:LocalAppData
    )) {
        if ([string]::IsNullOrWhiteSpace($base)) { continue }
        foreach ($relative in @("Docker\Docker\resources\bin\docker-compose.exe", "Docker\Docker\docker-compose.exe", "Docker\docker-compose.exe")) {
            $candidate = Join-Path $base $relative
            if ((Test-Path -LiteralPath $candidate) -and (-not $candidates.Contains($candidate))) {
                $candidates.Add($candidate)
            }
        }
    }
    return $candidates
}

function New-ComposeV1CompatFile {
    $source = Join-Path $ProjectRoot "docker-compose.yml"
    if (-not (Test-Path -LiteralPath $source)) { return $null }
    $destination = Join-Path $ProjectRoot ".flowdow-compose-v1.yml"
    try {
        $raw = [System.IO.File]::ReadAllText($source, [System.Text.Encoding]::UTF8)
        if ($raw -notmatch "(?m)^\s*version\s*:") {
            $raw = "version: `"2.4`"`n" + $raw.Replace("`r`n", "`n")
        }
        [System.IO.File]::WriteAllText($destination, $raw, $Utf8NoBom)
        return $destination
    }
    catch {
        Write-Log "Could not create Compose v1 compatibility file: $($_.Exception.Message)"
        return $null
    }
}

function Get-ComposeInvocation {
    param([switch]$Refresh)

    if (-not $Refresh -and $null -ne $script:ComposeInvocation) {
        return $script:ComposeInvocation
    }
    $script:ComposeInvocation = $null

    if (Test-CommandExists "docker") {
        $res = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "version")
        if ($res.ExitCode -eq 0) {
            $script:ComposeInvocation = [PSCustomObject]@{
                FilePath   = "docker"
                PrefixArgs = @("compose")
                Kind       = "v2"
                Version    = $res.Output
            }
            return $script:ComposeInvocation
        }
    }

    foreach ($exe in (Find-DockerComposeExe)) {
        $res = Invoke-NativeQuiet -FilePath $exe -Arguments @("version")
        if ($res.ExitCode -eq 0) {
            $prefix = @()
            $compat = New-ComposeV1CompatFile
            if (-not [string]::IsNullOrWhiteSpace($compat)) {
                $prefix = @("-f", $compat)
            }
            $script:ComposeInvocation = [PSCustomObject]@{
                FilePath   = $exe
                PrefixArgs = $prefix
                Kind       = "v1"
                Version    = $res.Output
            }
            return $script:ComposeInvocation
        }
    }

    return $null
}

function Invoke-ComposeQuiet {
    param([string[]]$Arguments = @())
    $invocation = Get-ComposeInvocation
    if ($null -eq $invocation) {
        return [PSCustomObject]@{ ExitCode = 127; Output = "docker compose is not available" }
    }
    $fullArgs = @()
    $fullArgs += $invocation.PrefixArgs
    $fullArgs += $Arguments
    return Invoke-NativeQuiet -FilePath $invocation.FilePath -Arguments $fullArgs
}

function Invoke-ComposeStreaming {
    param([string[]]$Arguments = @())
    $invocation = Get-ComposeInvocation
    if ($null -eq $invocation) {
        Write-Log "docker compose is not available"
        return 127
    }
    $fullArgs = @()
    $fullArgs += $invocation.PrefixArgs
    $fullArgs += $Arguments
    return Invoke-NativeStreaming -FilePath $invocation.FilePath -Arguments $fullArgs
}

function Get-DockerDesktopVersion {
    $exe = Find-DockerDesktopExe
    if ($null -ne $exe) {
        $version = Get-FileVersion -PathValue $exe
        if ($null -ne $version) { return $version }
    }
    foreach ($key in @(
        "HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop",
        "HKLM:\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop",
        "HKCU:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Docker Desktop"
    )) {
        try {
            $item = Get-ItemProperty -Path $key -ErrorAction Stop
            if (-not [string]::IsNullOrWhiteSpace($item.DisplayVersion)) {
                $candidates = @(@(([string]$item.DisplayVersion) -split "[^0-9\.]") | Where-Object { $_ })
                if ($candidates.Count -gt 0) {
                    $clean = ([string]$candidates[0]).Trim()
                    $parsed = New-Object System.Version(0, 0)
                    if ([Version]::TryParse($clean, [ref]$parsed)) { return $parsed }
                }
            }
        }
        catch {
        }
    }
    return $null
}

function Test-DockerDaemon {
    if (-not (Test-CommandExists "docker")) { return $false }
    $res = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.OSType}}")
    return ($res.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($res.Output))
}

function Test-DockerAccessDenied {
    if (-not (Test-CommandExists "docker")) { return $false }
    $res = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info")
    if ($res.ExitCode -eq 0) { return $false }
    $text = $res.Output.ToLowerInvariant()
    foreach ($needle in @("permission denied", "access is denied", "unauthorized")) {
        if ($text.Contains($needle)) { return $true }
    }
    return $false
}

function Test-DockerProcessesAlive {
    param([object]$LaunchedProcess = $null)
    if ($null -ne $LaunchedProcess) {
        try {
            if (-not $LaunchedProcess.HasExited) { return $true }
        }
        catch {
        }
    }
    foreach ($procName in @("Docker Desktop", "com.docker.backend", "Docker Desktop Backend", "com.docker.service")) {
        $p = Get-Process -Name $procName -ErrorAction SilentlyContinue
        if ($null -ne $p) { return $true }
    }
    try {
        $svc = Get-Service -Name "com.docker.service" -ErrorAction SilentlyContinue
        if ($null -ne $svc -and $svc.Status -in @("Running", "StartPending")) {
            return $true
        }
    }
    catch {
    }
    return $false
}

function Ensure-LinuxContainersMode {
    $osTypeRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.OSType}}")
    $osType = (($osTypeRes.Output -split "`r?`n") | Select-Object -First 1).Trim().ToLowerInvariant()
    if ($osTypeRes.ExitCode -eq 0 -and $osType -eq "linux") {
        return $true
    }
    $dockerCliExe = Join-Path $env:ProgramFiles "Docker\Docker\DockerCli.exe"
    if (Test-Path -LiteralPath $dockerCliExe) {
        Write-Log "Docker is in '$osType' mode; switching to Linux containers..."
        $switchRes = Invoke-NativeQuiet -FilePath $dockerCliExe -Arguments @("-SwitchLinuxEngine")
        Write-Log "SwitchLinuxEngine exit=$($switchRes.ExitCode) out=$($switchRes.Output)"
        for ($i = 0; $i -lt 15; $i++) {
            Start-Sleep -Seconds 2
            $recheck = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.OSType}}")
            $recheckType = (($recheck.Output -split "`r?`n") | Select-Object -First 1).Trim().ToLowerInvariant()
            if ($recheck.ExitCode -eq 0 -and $recheckType -eq "linux") { return $true }
        }
    }
    return $false
}

function Test-DockerSupport {
    param([object]$SysInfo)

    if (-not $SysInfo.Is64Bit) {
        return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_32bit") }
    }
    if ($SysInfo.ProductType -ne 1) {
        return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_server") }
    }
    if ($SysInfo.Major -lt 10) {
        return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_old_os" @($SysInfo.Build)) }
    }
    if ($SysInfo.Major -eq 10 -and $SysInfo.Build -lt 19044) {
        return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_old_build" @($SysInfo.Build)) }
    }
    if ($SysInfo.VirtEnabled -eq $false -and (-not $SysInfo.HypervisorPresent)) {
        return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_no_virt") }
    }

    try {
        $sysDrive = if ($env:SystemDrive) { $env:SystemDrive.TrimEnd(":") } else { "C" }
        $psDrive = Get-PSDrive -Name $sysDrive -ErrorAction SilentlyContinue
        if ($null -ne $psDrive -and $null -ne $psDrive.Free) {
            $freeGb = [math]::Round(($psDrive.Free / 1GB), 1)
            if ($freeGb -lt 4.0) {
                return [PSCustomObject]@{ Supported = $false; Reason = (Msg "reason_low_disk" @("${sysDrive}:", $freeGb)) }
            }
        }
    }
    catch {
    }

    return [PSCustomObject]@{ Supported = $true; Reason = "" }
}

function Get-DockerReadiness {
    $state = [PSCustomObject]@{
        CliPresent     = (Test-CommandExists "docker")
        DesktopPresent = ($null -ne (Find-DockerDesktopExe))
        DesktopVersion = $null
        Compose        = $null
        DaemonRunning  = $false
        AccessDenied   = $false
        Outdated       = $false
    }

    if ($state.DesktopPresent) {
        $state.DesktopVersion = Get-DockerDesktopVersion
        if ($null -ne $state.DesktopVersion) {
            if ($state.DesktopVersion.CompareTo($script:MinDockerDesktopVersion) -lt 0) {
                $state.Outdated = $true
            }
        }
    }

    if ($state.CliPresent) {
        $state.DaemonRunning = Test-DockerDaemon
        if (-not $state.DaemonRunning) {
            $state.AccessDenied = Test-DockerAccessDenied
        }
        else {
            $state.Compose = Get-ComposeInvocation -Refresh
        }
    }

    return $state
}

function Install-DockerDesktop {
    param([switch]$Upgrade)

    if ($Upgrade) {
        Write-Step (Msg "step_docker_upgrade")
    }
    else {
        Write-Step (Msg "step_docker_install")
    }
    $isAdmin = Test-IsAdmin

    if (-not $Upgrade -and $isAdmin) {
        $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
        if ($null -ne $wslCmd) {
            Write-Host (Msg "info_wsl_checking")
            $wslCheck = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
            if ($wslCheck.ExitCode -ne 0) {
                Write-Warn (Msg "warn_wsl_configuring")
                try {
                    $wslProc = Start-Process -FilePath "wsl.exe" -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru
                    $wslCode = 0
                    try {
                        if ($null -ne $wslProc -and $null -ne $wslProc.ExitCode) { $wslCode = [int]$wslProc.ExitCode }
                    }
                    catch {
                    }
                    if ($wslCode -ne 0 -and $wslCode -ne 3010) {
                        Write-Warn (Msg "warn_wsl_exit" @($wslCode))
                    }
                }
                catch {
                    Write-Warn (Msg "warn_uac_cancelled")
                }
            }
        }
    }

    $installed = $false
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($null -ne $winget) {
        if ($Upgrade) {
            Write-Host (Msg "info_winget_docker_upgrade")
            $wgArgs = @(
                "upgrade", "--id", "Docker.DockerDesktop", "-e",
                "--accept-package-agreements", "--accept-source-agreements", "--silent"
            )
        }
        else {
            Write-Host (Msg "info_winget_docker")
            $wgArgs = @(
                "install", "--id", "Docker.DockerDesktop", "-e",
                "--accept-package-agreements", "--accept-source-agreements", "--silent"
            )
        }
        $wgCode = Invoke-NativeStreaming -FilePath "winget" -Arguments $wgArgs
        Write-Log "winget docker exit=$wgCode (upgrade=$Upgrade)"
        Refresh-SessionPath
        if ($wgCode -eq 0) {
            $installed = $true
            if ($Upgrade) { Write-Ok (Msg "ok_winget_docker_upgraded") }
            else { Write-Ok (Msg "ok_winget_docker") }
        }
        elseif (-not $Upgrade -and ($null -ne (Find-DockerDesktopExe))) {
            $installed = $true
            Write-Ok (Msg "ok_winget_docker")
        }
        else {
            Write-Warn (Msg "warn_winget_docker_fail" @($wgCode))
        }
    }

    if (-not $installed) {
        if ($Upgrade -and (-not $isAdmin)) {
            Write-Warn (Msg "warn_docker_install_needs_admin")
            return "NO_ADMIN"
        }

        $arch = Get-EffectiveArch
        if ($arch -eq "x86") {
            return "INSTALL_FAILED"
        }
        $downloadUrl = "https://desktop.docker.com/win/main/$arch/Docker%20Desktop%20Installer.exe"
        $installerPath = Join-Path $env:TEMP "DockerDesktopInstaller.exe"

        Write-Host (Msg "info_downloading_docker" @($arch, $downloadUrl))
        Invoke-DownloadWithRetry -Uri $downloadUrl -OutFile $installerPath -Label (Msg "prog_downloading")

        if ($Upgrade) {
            Write-Host (Msg "info_running_docker_installer_upgrade")
        }
        else {
            Write-Host (Msg "info_running_docker_installer")
        }
        try {
            $procRes = Invoke-ProcessWithProgress -FilePath $installerPath -Arguments @("install", "--accept-license") -Label (Msg "prog_docker_install") -RunAs
        }
        catch {
            Write-Warn (Msg "warn_uac_cancelled")
            return "NO_ADMIN"
        }

        $installerCode = 0
        if ($null -ne $procRes -and $null -ne $procRes.ExitCode) { $installerCode = [int]$procRes.ExitCode }
        if ($installerCode -eq 3010) {
            return "REBOOT_REQUIRED"
        }
        if ($installerCode -ne 0) {
            return "INSTALL_FAILED"
        }

        Refresh-SessionPath
        if (($null -eq (Find-DockerDesktopExe)) -and (-not (Test-CommandExists "docker"))) {
            return "INSTALL_FAILED"
        }
        Write-Ok (Msg "ok_docker_installed")
    }

    Refresh-SessionPath
    return "OK"
}

function Invoke-DockerInstaller {
    param([switch]$Upgrade)
    try {
        return (Install-DockerDesktop -Upgrade:$Upgrade)
    }
    catch {
        Write-Log "Docker installer step failed (upgrade=$Upgrade): $($_.Exception.Message)"
        return "INSTALL_FAILED"
    }
}

function Start-DockerDesktopApp {
    param([string]$Exe)

    if ([string]::IsNullOrWhiteSpace($Exe)) { return $false }

    Write-Host (Msg "info_starting_docker_desktop")
    $launchedProc = $null
    try {
        $launchedProc = Start-Process -FilePath $Exe -PassThru
    }
    catch {
        Write-Log "Could not launch Docker Desktop: $($_.Exception.Message)"
        return $false
    }
    Write-Warn (Msg "warn_docker_accept_license")

    $timeoutSec = 180
    $restartAfterSec = 60
    $restarted = $false
    $startedAt = [DateTime]::UtcNow
    $deadline = $startedAt.AddSeconds($timeoutSec)

    while (-not (Test-DockerDaemon)) {
        $now = [DateTime]::UtcNow
        $elapsedSec = [int][math]::Floor(($now - $startedAt).TotalSeconds)
        if ((-not $restarted) -and $elapsedSec -ge $restartAfterSec -and (-not (Test-DockerProcessesAlive -LaunchedProcess $launchedProc))) {
            $restarted = $true
            Clear-InlineProgress
            Write-Warn (Msg "warn_docker_restart_attempt")
            try {
                $launchedProc = Start-Process -FilePath $Exe -PassThru
            }
            catch {
                Write-Log "Second Docker Desktop launch failed: $($_.Exception.Message)"
            }
            Start-Sleep -Seconds 3
        }
        if ($now -ge $deadline) {
            Clear-InlineProgress
            $wslStatus = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
            Write-Log "WSL status on Docker timeout: $($wslStatus.Output)"
            return $false
        }
        $pct = [int][math]::Min(99, [math]::Floor(($elapsedSec * 100) / $timeoutSec))
        Show-InlineProgress -Label (Msg "prog_docker_start") -Percent $pct -Detail "${elapsedSec}s / ${timeoutSec}s"
        Start-Sleep -Seconds 2
    }

    $doneSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
    Complete-InlineProgress -Label (Msg "prog_docker_start") -Detail "${doneSec}s"
    return $true
}

function Ensure-DockerReady {
    param(
        [switch]$AllowInstall,
        [switch]$AllowUpgrade
    )

    Write-Step (Msg "step_docker_check")
    Refresh-SessionPath
    $script:ComposeInvocation = $null
    $isAdmin = Test-IsAdmin
    $state = Get-DockerReadiness

    Write-Log "Docker readiness: cli=$($state.CliPresent) desktop=$($state.DesktopPresent) version=$($state.DesktopVersion) outdated=$($state.Outdated) daemon=$($state.DaemonRunning) accessDenied=$($state.AccessDenied) compose=$($state.Compose.Kind)"

    if ((-not $state.CliPresent) -and (-not $state.DesktopPresent)) {
        if (-not $AllowInstall) { return "NOT_INSTALLED" }
        if (-not $isAdmin) { return "NO_ADMIN" }
        $installState = Invoke-DockerInstaller
        if ($installState -ne "OK") { return $installState }
        Refresh-SessionPath
        $script:ComposeInvocation = $null
        $state = Get-DockerReadiness
    }

    if ($state.DesktopPresent -and $state.Outdated) {
        $versionText = if ($null -ne $state.DesktopVersion) { $state.DesktopVersion.ToString() } else { "unknown" }
        Write-Warn (Msg "warn_docker_outdated" @($versionText, (Get-MinDockerDesktopVersion).ToString()))
        $usableNow = ($state.DaemonRunning -and $null -ne $state.Compose)
        if ($AllowUpgrade -and $isAdmin -and (-not $usableNow)) {
            $upgradeState = Invoke-DockerInstaller -Upgrade
            if ($upgradeState -eq "OK" -or $upgradeState -eq "REBOOT_REQUIRED") {
                Write-Ok (Msg "ok_docker_upgraded")
                Refresh-SessionPath
                $script:ComposeInvocation = $null
                $state = Get-DockerReadiness
                if ($upgradeState -eq "REBOOT_REQUIRED" -and (-not $state.DaemonRunning)) {
                    return "REBOOT_REQUIRED"
                }
            }
            else {
                Write-Warn (Msg "warn_docker_upgrade_failed" @($upgradeState))
            }
        }
        else {
            Write-Log "Docker Desktop upgrade skipped (admin=$isAdmin, allowUpgrade=$AllowUpgrade, usable=$usableNow)"
        }
    }

    if (-not $state.CliPresent) {
        if ($state.Outdated) { return "OUTDATED" }
        return "NOT_INSTALLED"
    }

    if ((-not $state.DaemonRunning) -and $state.AccessDenied) {
        if (-not $isAdmin) { return "ACCESS_DENIED" }
    }

    if (-not $state.DaemonRunning) {
        $dockerExe = Find-DockerDesktopExe
        if ($null -eq $dockerExe) {
            if ($AllowInstall -and $isAdmin) {
                $installState = Invoke-DockerInstaller
                if ($installState -ne "OK") { return $installState }
                Refresh-SessionPath
                $script:ComposeInvocation = $null
                $state = Get-DockerReadiness
            }
            if (-not $state.DaemonRunning) {
                if ($state.Outdated) { return "OUTDATED" }
                return "NOT_RUNNING"
            }
        }
        else {
            if (-not (Start-DockerDesktopApp -Exe $dockerExe)) {
                if ($state.AccessDenied) { return "ACCESS_DENIED" }
                if ($state.Outdated) { return "OUTDATED" }
                return "NOT_RUNNING"
            }
            $state = Get-DockerReadiness
            if (-not $state.DaemonRunning) {
                if ($state.Outdated) { return "OUTDATED" }
                return "NOT_RUNNING"
            }
        }
    }

    if ($null -eq $state.Compose) {
        $state.Compose = Get-ComposeInvocation -Refresh
    }

    if ($null -eq $state.Compose) {
        if ($AllowUpgrade -and $isAdmin) {
            Write-Warn (Msg "warn_docker_compose_missing_try_upgrade")
            $upgradeState = Invoke-DockerInstaller -Upgrade
            if ($upgradeState -eq "OK") {
                Refresh-SessionPath
                $script:ComposeInvocation = $null
                $state.Compose = Get-ComposeInvocation -Refresh
            }
        }
        if ($null -eq $state.Compose) {
            if ($state.Outdated) { return "OUTDATED" }
            return "NO_COMPOSE"
        }
    }

    if ($state.Compose.Kind -eq "v1") {
        Write-Warn (Msg "warn_docker_compose_v1")
    }

    [void](Ensure-LinuxContainersMode)
    Write-Ok (Msg "ok_docker_ready")
    return "OK"
}

function Get-DockerContainerWorkingDir {
    param([string]$ContainerName)
    $inspectRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("inspect", "-f", "{{json .Config.Labels}}", $ContainerName)
    if ($inspectRes.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($inspectRes.Output)) {
        return $null
    }
    try {
        $labels = $inspectRes.Output | ConvertFrom-Json
        if ($null -eq $labels) { return $null }
        $prop = $labels.PSObject.Properties["com.docker.compose.project.working_dir"]
        if ($null -ne $prop -and -not [string]::IsNullOrWhiteSpace([string]$prop.Value)) {
            return ([string]$prop.Value).Trim()
        }
    }
    catch {
    }
    return $null
}

function Resolve-ContainerAndPorts {
    param([string]$EnvPath)
    Write-Step (Msg "step_ports_check")

    foreach ($cName in @("flowdow-web", "flowdow-db")) {
        $existingDirRaw = Get-DockerContainerWorkingDir -ContainerName $cName
        if (-not [string]::IsNullOrWhiteSpace($existingDirRaw)) {
            $existingDir = $existingDirRaw.TrimEnd('\', '/')
            $currentDirNorm = $ProjectRoot.TrimEnd('\', '/')
            if ($existingDir.Replace('\', '/') -ne $currentDirNorm.Replace('\', '/')) {
                throw (Msg "err_container_other_dir" @($cName, $existingDir))
            }
        }
    }

    $webRunning = Invoke-NativeQuiet -FilePath "docker" -Arguments @("ps", "-q", "-f", "name=^flowdow-web$")
    $appPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Default "8000"
    $appPort = 8000
    [void][int]::TryParse($appPortRaw, [ref]$appPort)

    if ([string]::IsNullOrWhiteSpace($webRunning.Output) -and (Test-PortListening -Port $appPort)) {
        $freeWebPort = Find-FreePort -StartPort 8001 -EndPort 8030
        Write-Warn (Msg "warn_web_port_busy" @($appPort, $freeWebPort))
        Set-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Value "$freeWebPort"
        $appPort = $freeWebPort
    }

    $dbRunning = Invoke-NativeQuiet -FilePath "docker" -Arguments @("ps", "-q", "-f", "name=^flowdow-db$")
    $hostDbPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "HOST_DB_PORT" -Default "5432"
    $hostDbPort = 5432
    [void][int]::TryParse($hostDbPortRaw, [ref]$hostDbPort)

    if ([string]::IsNullOrWhiteSpace($dbRunning.Output) -and (Test-PortListening -Port $hostDbPort)) {
        $freeDbPort = Find-FreePort -StartPort 5433 -EndPort 5460
        Write-Warn (Msg "warn_db_port_busy" @($hostDbPort, $freeDbPort))
        Set-EnvValue -EnvPath $EnvPath -Key "HOST_DB_PORT" -Value "$freeDbPort"
    }

    Write-Ok (Msg "ok_web_port" @($appPort))
    return $appPort
}

function Write-DockerLogsTail {
    $logs = Invoke-ComposeQuiet -Arguments @("logs", "--tail=60", "web", "db")
    if (-not [string]::IsNullOrWhiteSpace($logs.Output)) {
        Write-Log $logs.Output
        Write-Host $logs.Output
    }
}

function Wait-ForDockerAppHealthy {
    param([int]$AppPort)
    Write-Step (Msg "step_wait_healthy")
    $healthUrl = "http://127.0.0.1:$AppPort/health/"
    $timeoutSec = 300
    $startedAt = [DateTime]::UtcNow
    $deadline = $startedAt.AddSeconds($timeoutSec)

    while ([DateTime]::UtcNow -lt $deadline) {
        if (Test-FlowdowHealthEndpoint -Port $AppPort) {
            $doneSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
            Complete-InlineProgress -Label (Msg "prog_health_wait") -Detail "${doneSec}s"
            Write-Ok (Msg "ok_app_healthy" @($healthUrl))
            return
        }
        $state = Invoke-NativeQuiet -FilePath "docker" -Arguments @("inspect", "-f", "{{.State.Status}}", "flowdow-web")
        $status = $state.Output.Trim()
        if ($state.ExitCode -eq 0 -and $status -in @("exited", "dead")) {
            Clear-InlineProgress
            Write-DockerLogsTail
            throw (Msg "err_container_exited" @($LogFile))
        }
        $elapsedSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
        $pct = [int][math]::Min(99, [math]::Floor(($elapsedSec * 100) / $timeoutSec))
        Show-InlineProgress -Label (Msg "prog_health_wait") -Percent $pct -Detail "${elapsedSec}s / ${timeoutSec}s"
        Start-Sleep -Seconds 2
    }

    Clear-InlineProgress
    Write-DockerLogsTail
    throw (Msg "err_app_timeout" @($healthUrl, $timeoutSec))
}

function Start-DockerFlowdowServer {
    $envPath = Ensure-EnvironmentFile -RuntimeMode "docker"
    $appPort = Resolve-ContainerAndPorts -EnvPath $envPath

    if (-not (Test-Path $StateDir)) {
        New-Item -ItemType Directory -Path $StateDir -Force | Out-Null
    }
    [System.IO.File]::WriteAllText($ModeFile, "docker", $Utf8NoBom)

    Push-Location $ProjectRoot
    try {
        Write-Step (Msg "step_docker_up")
        Write-Host (Msg "info_docker_first_build")
        $upCode = Invoke-ComposeStreaming -Arguments @("up", "-d", "--build")
        if ($upCode -ne 0) {
            Write-Warn (Msg "warn_docker_compose_up_retry" @($upCode))
            [void](Invoke-ComposeQuiet -Arguments @("down", "--remove-orphans"))
            Start-Sleep -Seconds 3
            $upCode = Invoke-ComposeStreaming -Arguments @("up", "-d", "--build")
        }
        if ($upCode -ne 0) {
            Write-Warn (Msg "warn_docker_compose_up_retry_nobuild" @($upCode))
            $upCode = Invoke-ComposeStreaming -Arguments @("up", "-d")
        }
        if ($upCode -ne 0) {
            throw (Msg "err_docker_compose_up" @($upCode))
        }

        $healthy = $false
        for ($attempt = 1; $attempt -le 2; $attempt++) {
            try {
                Wait-ForDockerAppHealthy -AppPort $appPort
                $healthy = $true
                break
            }
            catch {
                if ($attempt -ge 2) { throw }
                Write-Warn (Msg "warn_docker_health_retry" @($_.Exception.Message))
                [void](Invoke-ComposeQuiet -Arguments @("up", "-d"))
                Start-Sleep -Seconds 3
            }
        }
        if (-not $healthy) {
            throw (Msg "err_app_timeout" @("http://127.0.0.1:$appPort/health/", 300))
        }

        Write-Step (Msg "step_migrations")
        $migRes = Invoke-ComposeQuiet -Arguments @("exec", "-T", "web", "python", "manage.py", "migrate", "--noinput")
        if ($migRes.ExitCode -ne 0) {
            Start-Sleep -Seconds 3
            $migRes = Invoke-ComposeQuiet -Arguments @("exec", "-T", "web", "python", "manage.py", "migrate", "--noinput")
        }
        if ($migRes.ExitCode -ne 0) {
            throw (Msg "err_migrations" @($migRes.Output))
        }
        Write-Ok (Msg "ok_migrations")

        Ensure-AdminAccount -RuntimeMode "docker"
    }
    finally {
        Pop-Location
    }

    return $appPort
}

function Stop-DockerContainers {
    if (-not (Test-DockerDaemon)) {
        return $false
    }
    $containerExists = $false
    foreach ($cName in @("flowdow-web", "flowdow-db")) {
        $existingDirRaw = Get-DockerContainerWorkingDir -ContainerName $cName
        if (-not [string]::IsNullOrWhiteSpace($existingDirRaw)) {
            $existingDir = $existingDirRaw.TrimEnd('\', '/')
            $currentDirNorm = $ProjectRoot.TrimEnd('\', '/')
            if ($existingDir.Replace('\', '/') -eq $currentDirNorm.Replace('\', '/')) {
                $containerExists = $true
                break
            }
        }
    }
    if (-not $containerExists) { return $false }

    if ($null -ne (Get-ComposeInvocation)) {
        Push-Location $ProjectRoot
        try {
            $downRes = Invoke-ComposeQuiet -Arguments @("down")
            if ($downRes.ExitCode -eq 0) {
                Write-Ok (Msg "ok_stopped_docker")
                return $true
            }
        }
        finally {
            Pop-Location
        }
    }

    $stopRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("stop", "flowdow-web", "flowdow-db")
    if ($stopRes.ExitCode -eq 0) {
        Write-Ok (Msg "ok_stopped_docker")
        return $true
    }
    return $false
}
