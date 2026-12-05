param(
    [ValidateSet("auto", "docker", "local")]
    [string]$Mode = "auto",
    [ValidateSet("ru", "en")]
    [string]$Lang = "ru",
    [switch]$NoBrowser,
    [switch]$NoPause,
    [switch]$SkipAdminPrompt,
    [switch]$Stop
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

try {
    [Console]::OutputEncoding = $Utf8NoBom
    [Console]::InputEncoding = $Utf8NoBom
}
catch {
}
$OutputEncoding = $Utf8NoBom

try {
    $proto = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    try {
        $proto = $proto -bor ([Net.SecurityProtocolType]12288)
    }
    catch {
    }
    [Net.ServicePointManager]::SecurityProtocol = $proto
}
catch {
}

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$StateDir = Join-Path $ProjectRoot ".flowdow"
$PidFile = Join-Path $StateDir "server.pid"
$ModeFile = Join-Path $StateDir "mode.txt"
$script:ServerOutLog = Join-Path $StateDir "server.out.log"
$script:ServerErrLog = Join-Path $StateDir "server.err.log"
$LogFile = Join-Path $env:TEMP "flowdow_windows_setup.log"

foreach ($helperRel in @(
    "windows\messages.ps1",
    "windows\common.ps1",
    "windows\docker.ps1",
    "windows\local_python.ps1"
)) {
    $helperPath = Join-Path $PSScriptRoot $helperRel
    if (-not (Test-Path $helperPath)) {
        Write-Host "[ERROR] Required setup helper missing: $helperPath" -ForegroundColor Red
        Write-Host "Make sure you extracted the complete Flowdow ZIP archive before running start_windows.bat." -ForegroundColor Yellow
        exit 1
    }
}

. (Join-Path $PSScriptRoot "windows\messages.ps1")
. (Join-Path $PSScriptRoot "windows\common.ps1")
. (Join-Path $PSScriptRoot "windows\docker.ps1")
. (Join-Path $PSScriptRoot "windows\local_python.ps1")

$script:Messages = Load-Messages -Language $Lang -CatalogPath (Join-Path $PSScriptRoot "windows_setup_messages.json")
$savedEnvVars = Save-ProcessEnvVars

function Stop-FlowdowServers {
    Write-Step (Msg "step_stop")
    $stoppedLocal = Stop-LocalServer
    $stoppedDocker = Stop-DockerContainers
    if (-not $stoppedLocal -and -not $stoppedDocker) {
        Write-Host (Msg "info_nothing_running")
    }
}

function Get-DockerStateReason {
    param([string]$State)
    switch ($State) {
        "NO_ADMIN" { return (Msg "reason_no_admin") }
        "NO_CLI" { return (Msg "reason_docker_not_installed") }
        "NOT_INSTALLED" { return (Msg "reason_docker_not_installed") }
        "INSTALL_FAILED" { return (Msg "reason_docker_install_failed") }
        "OUTDATED" { return (Msg "reason_docker_outdated") }
        "NO_COMPOSE" { return (Msg "reason_docker_no_compose") }
        "NOT_RUNNING" { return (Msg "reason_docker_not_running") }
        "ACCESS_DENIED" { return (Msg "reason_docker_access_denied") }
        "REBOOT_REQUIRED" { return (Msg "reason_docker_reboot") }
        default { return $State }
    }
}

function Stop-ProjectDockerLeftovers {
    try {
        if (Test-DockerDaemon) {
            $stopped = Stop-DockerContainers
            if ((-not $stopped) -and ($null -ne (Get-ComposeInvocation))) {
                Push-Location $ProjectRoot
                try {
                    [void](Invoke-ComposeQuiet -Arguments @("down", "--remove-orphans"))
                }
                finally {
                    Pop-Location
                }
            }
        }
    }
    catch {
        Write-Log "Docker cleanup after a failed start was skipped: $($_.Exception.Message)"
    }
}

try {
    Clear-ConflictingEnvVars
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    [System.IO.File]::WriteAllText($LogFile, "", $Utf8NoBom)
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host (Msg "banner_title") -ForegroundColor Cyan
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host (Msg "log_location" @($LogFile)) -ForegroundColor DarkGray

    if ($Stop) {
        Stop-FlowdowServers
        if (-not $NoPause -and (-not [Console]::IsInputRedirected)) {
            [void](Read-Host (Msg "prompt_close"))
        }
        exit 0
    }

    Write-Step (Msg "step_check_folder")
    $projNorm = Resolve-FullPathNo83 -PathValue $ProjectRoot
    $tempNorm = Resolve-FullPathNo83 -PathValue $env:TEMP
    if ($tempNorm -and (($projNorm -eq $tempNorm) -or $projNorm.StartsWith(($tempNorm + [System.IO.Path]::DirectorySeparatorChar), [System.StringComparison]::OrdinalIgnoreCase))) {
        throw (Msg "err_temp_folder" @($ProjectRoot))
    }
    foreach ($required in @("manage.py", "pyproject.toml", ".env.example", "scripts\admin_bootstrap.py")) {
        if (-not (Test-Path (Join-Path $ProjectRoot $required))) {
            throw (Msg "err_missing_file" @($required, $ProjectRoot))
        }
    }
    $probeFile = Join-Path $ProjectRoot ".flowdow_write_test.tmp"
    try {
        "ok" | Set-Content -Path $probeFile -Encoding ASCII
        Remove-Item -Path $probeFile -Force
    }
    catch {
        throw (Msg "err_no_write_access" @($ProjectRoot))
    }
    Write-Ok (Msg "ok_folder_checked" @($ProjectRoot))

    $sysInfo = Get-WindowsSystemInfo
    Write-Log "OS=$($sysInfo.Caption) Ver=$($sysInfo.Major).$($sysInfo.Minor) Build=$($sysInfo.Build) ProductType=$($sysInfo.ProductType) Is64Bit=$($sysInfo.Is64Bit) Virt=$($sysInfo.VirtEnabled) Hypervisor=$($sysInfo.HypervisorPresent)"

    Write-Step (Msg "step_select_mode")
    $selectedMode = $null
    $isAdmin = Test-IsAdmin
    Write-Log "Running with administrator rights: $isAdmin"
    if (-not $isAdmin) {
        Write-Host (Msg "info_no_admin")
    }

    if ($Mode -eq "local") {
        Write-Host (Msg "info_mode_forced_local")
        $selectedMode = "local"
    }
    elseif ($Mode -eq "docker") {
        Write-Host (Msg "info_mode_forced_docker")
        foreach ($reqDocker in @("docker-compose.yml", "Dockerfile")) {
            if (-not (Test-Path (Join-Path $ProjectRoot $reqDocker))) {
                throw (Msg "err_missing_file" @($reqDocker, $ProjectRoot))
            }
        }
        $dockerState = Ensure-DockerReady -AllowInstall -AllowUpgrade
        if ($dockerState -eq "REBOOT_REQUIRED") {
            Write-Warn (Msg "warn_docker_reboot_required")
            Write-Host (Msg "info_reboot_and_restart") -ForegroundColor Yellow
            exit 0
        }
        if ($dockerState -ne "OK") {
            throw (Msg "err_docker_forced_unavailable" @((Get-DockerStateReason $dockerState)))
        }
        $selectedMode = "docker"
    }
    else {
        $envPathExisting = Join-Path $ProjectRoot ".env"
        $existingDbEngine = Get-EnvValue -EnvPath $envPathExisting -Key "DB_ENGINE"
        $modeHint = if (Test-Path $ModeFile) { ([System.IO.File]::ReadAllText($ModeFile, $Utf8NoBom)).Trim() } else { "" }
        $hasExistingLocal = (($existingDbEngine -like "*sqlite*") -and (($modeHint -eq "local") -or (Test-Path (Join-Path $ProjectRoot ".venv")) -or (Test-Path (Join-Path $ProjectRoot "flowdow.sqlite3"))))

        $dockerWebRunning = $false
        if (Test-DockerDaemon) {
            $wr = Invoke-NativeQuiet -FilePath "docker" -Arguments @("ps", "-q", "-f", "name=^flowdow-web$")
            if (-not [string]::IsNullOrWhiteSpace($wr.Output)) {
                $existingDirRaw = Get-DockerContainerWorkingDir -ContainerName "flowdow-web"
                if ((Test-SameProjectDirectory -ContainerDirRaw $existingDirRaw) -and ($null -ne (Get-ComposeInvocation))) {
                    $dockerWebRunning = $true
                }
            }
        }

        $dockerFilesPresent = ((Test-Path (Join-Path $ProjectRoot "docker-compose.yml")) -and (Test-Path (Join-Path $ProjectRoot "Dockerfile")))

        if ($dockerWebRunning) {
            $selectedMode = "docker"
        }
        elseif ($hasExistingLocal) {
            Write-Ok (Msg "info_existing_local_mode")
            $selectedMode = "local"
        }
        elseif (-not $dockerFilesPresent) {
            $selectedMode = "local"
        }
        else {
            $readiness = Get-DockerReadiness
            $dockerUsable = ($readiness.DaemonRunning -and $null -ne $readiness.Compose)
            if ($dockerUsable) {
                if ($readiness.Outdated) {
                    $versionText = if ($null -ne $readiness.DesktopVersion) { $readiness.DesktopVersion.ToString() } else { "unknown" }
                    Write-Warn (Msg "warn_docker_outdated" @($versionText, (Get-MinDockerDesktopVersion).ToString()))
                }
                $selectedMode = "docker"
            }
            else {
                $support = Test-DockerSupport -SysInfo $sysInfo
                if (-not $support.Supported) {
                    Write-Warn (Msg "warn_docker_unsupported" @($support.Reason))
                    Write-Warn (Msg "warn_switching_to_local")
                    $selectedMode = "local"
                }
                else {
                    $dockerInstalled = ($readiness.CliPresent -or $readiness.DesktopPresent)
                    if ($dockerInstalled) {
                        Write-Host (Msg "info_docker_checking_existing")
                        $dockerState = Ensure-DockerReady -AllowUpgrade:$isAdmin
                    }
                    elseif ($isAdmin) {
                        Write-Host (Msg "info_docker_supported" @($sysInfo.Caption))
                        $dockerState = Ensure-DockerReady -AllowInstall -AllowUpgrade
                    }
                    else {
                        Write-Host (Msg "info_local_mode_no_admin")
                        $dockerState = "NO_ADMIN"
                    }

                    if ($dockerState -eq "OK") {
                        $selectedMode = "docker"
                    }
                    elseif ($dockerState -eq "REBOOT_REQUIRED") {
                        Write-Warn (Msg "warn_docker_reboot_required")
                        Write-Host (Msg "info_reboot_not_needed_for_local") -ForegroundColor Yellow
                        Stop-ProjectDockerLeftovers
                        $selectedMode = "local"
                    }
                    else {
                        Write-Warn (Msg "warn_docker_unavailable_fallback" @((Get-DockerStateReason $dockerState)))
                        Write-Warn (Msg "warn_switching_to_local")
                        Stop-ProjectDockerLeftovers
                        $selectedMode = "local"
                    }
                }
            }
        }
    }

    $appPort = 8000
    if ($selectedMode -eq "docker") {
        try {
            $appPort = Start-DockerFlowdowServer
        }
        catch {
            if ($Mode -eq "docker") {
                throw
            }
            Write-Warn (Msg "warn_docker_failed_fallback" @($_.Exception.Message))
            Stop-ProjectDockerLeftovers
            $selectedMode = "local"
        }
    }

    if ($selectedMode -eq "local") {
        if (-not (Test-Path $StateDir)) {
            New-Item -ItemType Directory -Path $StateDir -Force | Out-Null
        }
        [System.IO.File]::WriteAllText($ModeFile, "local", $Utf8NoBom)

        $envPath = Ensure-EnvironmentFile -RuntimeMode "local"
        Sync-EnvVarsFromDotEnv -EnvPath $envPath
        $basePython = Ensure-Python312 -SysInfo $sysInfo
        $venvPython = Ensure-LocalEnvironmentAndDeps -BasePython $basePython -EnvPath $envPath

        Push-Location $ProjectRoot
        try {
            $appPort = Start-LocalFlowdowServer -VenvPython $venvPython -EnvPath $envPath
        }
        finally {
            Pop-Location
        }
    }

    $appHost = if ($selectedMode -eq "local") { "127.0.0.1" } else { "localhost" }
    $appUrl = "http://${appHost}:$appPort"
    $modeLabel = if ($selectedMode -eq "docker") { Msg "mode_label_docker" } else { Msg "mode_label_local" }

    Write-Host ""
    Write-Host "=====================================================" -ForegroundColor Green
    Write-Host (Msg "ok_success_banner" @($modeLabel)) -ForegroundColor Green
    Write-Host "=====================================================" -ForegroundColor Green
    Write-Host (Msg "summary_url" @($appUrl))
    Write-Host (Msg "summary_users" @($appUrl))
    Write-Host (Msg "summary_audit" @($appUrl))
    if ($selectedMode -eq "docker") {
        Write-Host (Msg "summary_stop_docker")
    }
    else {
        Write-Host (Msg "summary_stop_local")
        Write-Host (Msg "summary_server_log" @($script:ServerErrLog))
        if (-not $isAdmin) {
            Write-Host (Msg "info_local_no_admin_summary")
        }
    }
    Write-Host (Msg "summary_log" @($LogFile))
    Write-Host ""

    if (-not $NoBrowser) {
        try {
            Start-Process $appUrl | Out-Null
        }
        catch {
            Write-Warn (Msg "warn_browser_open_failed" @($appUrl))
        }
    }
    if (-not $NoPause -and (-not [Console]::IsInputRedirected)) {
        [void](Read-Host (Msg "prompt_finish"))
    }
    exit 0
}
catch {
    Write-Host ""
    Write-Err $_.Exception.Message
    Write-Host ""
    Write-Host (Msg "err_hints_title") -ForegroundColor Yellow
    Write-Host (Msg "err_hint_1")
    Write-Host (Msg "err_hint_2")
    Write-Host (Msg "err_hint_3")
    Write-Host (Msg "err_hint_4" @($LogFile))
    Write-Host (Msg "err_hint_5")
    exit 1
}
finally {
    Restore-ProcessEnvVars -Saved $savedEnvVars
}
