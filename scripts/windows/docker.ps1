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
    $candidates = @(
        (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe"),
        (Join-Path ${env:ProgramFiles(x86)} "Docker\Docker\Docker Desktop.exe"),
        (Join-Path $env:LocalAppData "Docker\Docker Desktop.exe")
    )
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path $candidate)) {
            return $candidate
        }
    }
    return $null
}

function Test-DockerDaemon {
    $cmd = Get-Command docker -ErrorAction SilentlyContinue
    if ($null -eq $cmd) { return $false }
    $res = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.OSType}}")
    return ($res.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($res.Output))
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
    if ($osTypeRes.ExitCode -eq 0 -and $osTypeRes.Output.Trim() -eq "linux") {
        return $true
    }
    $dockerCliExe = Join-Path $env:ProgramFiles "Docker\Docker\DockerCli.exe"
    if (Test-Path $dockerCliExe) {
        Write-Log "Docker is in $($osTypeRes.Output) mode; switching to Linux containers..."
        $switchRes = Invoke-NativeQuiet -FilePath $dockerCliExe -Arguments @("-SwitchLinuxEngine")
        Write-Log "SwitchLinuxEngine exit=$($switchRes.ExitCode) out=$($switchRes.Output)"
        Start-Sleep -Seconds 5
        $recheck = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.OSType}}")
        return ($recheck.ExitCode -eq 0 -and $recheck.Output.Trim() -eq "linux")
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

function Install-DockerDesktop {
    Write-Step (Msg "step_docker_install")

    $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
    if ($null -ne $wslCmd) {
        Write-Host (Msg "info_wsl_checking")
        $wslCheck = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
        if ($wslCheck.ExitCode -ne 0) {
            Write-Warn (Msg "warn_wsl_configuring")
            try {
                $wslProc = Start-Process -FilePath "wsl.exe" -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru
                if ($wslProc.ExitCode -ne 0 -and $wslProc.ExitCode -ne 3010) {
                    Write-Warn (Msg "warn_wsl_exit" @($wslProc.ExitCode))
                }
            }
            catch {
                throw (Msg "warn_uac_cancelled")
            }
        }
    }

    $installed = $false
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($null -ne $winget) {
        Write-Host (Msg "info_winget_docker")
        $wgCode = Invoke-NativeStreaming -FilePath "winget" -Arguments @(
            "install", "--id", "Docker.DockerDesktop", "-e",
            "--accept-package-agreements", "--accept-source-agreements", "--silent"
        )
        Write-Log "winget docker exit=$wgCode"
        Refresh-SessionPath
        if ($wgCode -eq 0 -or ($null -ne (Find-DockerDesktopExe))) {
            $installed = $true
            Write-Ok (Msg "ok_winget_docker")
        }
        else {
            Write-Warn (Msg "warn_winget_docker_fail" @($wgCode))
        }
    }

    if (-not $installed) {
        $arch = Get-EffectiveArch
        if ($arch -eq "x86") {
            throw (Msg "reason_32bit")
        }
        $downloadUrl = "https://desktop.docker.com/win/main/$arch/Docker%20Desktop%20Installer.exe"
        $installerPath = Join-Path $env:TEMP "DockerDesktopInstaller.exe"

        Write-Host (Msg "info_downloading_docker" @($arch, $downloadUrl))
        Invoke-DownloadWithRetry -Uri $downloadUrl -OutFile $installerPath -Label (Msg "prog_downloading")

        Write-Host (Msg "info_running_docker_installer")
        try {
            $procRes = Invoke-ProcessWithProgress -FilePath $installerPath -Arguments @("install", "--accept-license") -Label (Msg "prog_docker_install") -RunAs
        }
        catch {
            throw (Msg "warn_uac_cancelled")
        }

        if ($procRes.ExitCode -eq 3010) {
            return "REBOOT_REQUIRED"
        }
        if ($procRes.ExitCode -ne 0) {
            throw (Msg "err_docker_installer_code" @($procRes.ExitCode))
        }
        Write-Ok (Msg "ok_docker_installed")
    }

    Refresh-SessionPath
    return "OK"
}

function Ensure-DockerReady {
    param([switch]$AllowInstall)

    Write-Step (Msg "step_docker_check")
    Refresh-SessionPath

    $dockerExe = Find-DockerDesktopExe
    $dockerCli = Get-Command docker -ErrorAction SilentlyContinue

    if ($null -eq $dockerCli -and $null -eq $dockerExe) {
        if (-not $AllowInstall) {
            throw (Msg "err_docker_cli_missing")
        }
        $installState = Install-DockerDesktop
        if ($installState -eq "REBOOT_REQUIRED") {
            return "REBOOT_REQUIRED"
        }
        $dockerExe = Find-DockerDesktopExe
        $dockerCli = Get-Command docker -ErrorAction SilentlyContinue
    }

    if ($null -eq $dockerCli) {
        throw (Msg "err_docker_cli_missing")
    }

    $composeRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "version")
    if ($composeRes.ExitCode -ne 0) {
        throw (Msg "err_docker_compose_missing")
    }

    if (-not (Test-DockerDaemon)) {
        if ($null -eq $dockerExe) {
            throw (Msg "err_docker_exe_missing")
        }
        Write-Host (Msg "info_starting_docker_desktop")
        $launchedProc = Start-Process -FilePath $dockerExe -PassThru
        Write-Warn (Msg "warn_docker_accept_license")

        $timeoutSec = 180
        $startedAt = [DateTime]::UtcNow
        $deadline = $startedAt.AddSeconds($timeoutSec)

        while (-not (Test-DockerDaemon)) {
            $now = [DateTime]::UtcNow
            $elapsedSec = [int][math]::Floor(($now - $startedAt).TotalSeconds)
            if ($elapsedSec -ge 45 -and (-not (Test-DockerProcessesAlive -LaunchedProcess $launchedProc))) {
                Clear-InlineProgress
                throw (Msg "err_docker_early_exit")
            }
            if ($now -ge $deadline) {
                Clear-InlineProgress
                $wslStatus = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
                Write-Log "WSL status on timeout: $($wslStatus.Output)"
                throw (Msg "err_docker_timeout" @($timeoutSec))
            }
            $pct = [int][math]::Min(99, [math]::Floor(($elapsedSec * 100) / $timeoutSec))
            Show-InlineProgress -Label (Msg "prog_docker_start") -Percent $pct -Detail "${elapsedSec}s / ${timeoutSec}s"
            Start-Sleep -Seconds 2
        }
        $doneSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
        Complete-InlineProgress -Label (Msg "prog_docker_start") -Detail "${doneSec}s"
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

function Wait-ForDockerAppHealthy {
    param([int]$AppPort)
    Write-Step (Msg "step_wait_healthy")
    $healthUrl = "http://127.0.0.1:$AppPort/health/"
    $timeoutSec = 240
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
        if ($state.ExitCode -eq 0 -and $state.Output -eq "exited") {
            Clear-InlineProgress
            $logs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
            Write-Log $logs.Output
            Write-Host $logs.Output
            throw (Msg "err_container_exited" @($LogFile))
        }
        $elapsedSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
        $pct = [int][math]::Min(99, [math]::Floor(($elapsedSec * 100) / $timeoutSec))
        Show-InlineProgress -Label (Msg "prog_health_wait") -Percent $pct -Detail "${elapsedSec}s / ${timeoutSec}s"
        Start-Sleep -Seconds 2
    }

    Clear-InlineProgress
    $tailLogs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
    Write-Log $tailLogs.Output
    Write-Host $tailLogs.Output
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
        $upCode = Invoke-NativeStreaming -FilePath "docker" -Arguments @("compose", "up", "-d", "--build")
        if ($upCode -ne 0) {
            throw (Msg "err_docker_compose_up" @($upCode))
        }

        Wait-ForDockerAppHealthy -AppPort $appPort

        Write-Step (Msg "step_migrations")
        $migRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "exec", "-T", "web", "python", "manage.py", "migrate", "--noinput")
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
    if ($containerExists) {
        Push-Location $ProjectRoot
        try {
            $downRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "down")
            if ($downRes.ExitCode -eq 0) {
                Write-Ok (Msg "ok_stopped_docker")
                return $true
            }
        }
        finally {
            Pop-Location
        }
    }
    return $false
}
