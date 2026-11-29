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
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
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

try {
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
        $dockerState = Ensure-DockerReady -AllowInstall
        if ($dockerState -eq "REBOOT_REQUIRED") {
            Write-Warn (Msg "warn_docker_reboot_required")
            Write-Host (Msg "info_reboot_and_restart") -ForegroundColor Yellow
            exit 0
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
                if (-not [string]::IsNullOrWhiteSpace($existingDirRaw)) {
                    $existingDir = $existingDirRaw.TrimEnd('\', '/')
                    $currentDirNorm = $ProjectRoot.TrimEnd('\', '/')
                    if ($existingDir.Replace('\', '/') -eq $currentDirNorm.Replace('\', '/')) {
                        $dockerWebRunning = $true
                    }
                }
            }
        }

        if ($dockerWebRunning) {
            $selectedMode = "docker"
        }
        elseif ($hasExistingLocal) {
            Write-Ok (Msg "info_existing_local_mode")
            $selectedMode = "local"
        }
        elseif (-not ((Test-Path (Join-Path $ProjectRoot "docker-compose.yml")) -and (Test-Path (Join-Path $ProjectRoot "Dockerfile")))) {
            $selectedMode = "local"
        }
        else {
            $dockerInstalled = ($null -ne (Find-DockerDesktopExe)) -or ($null -ne (Get-Command docker -ErrorAction SilentlyContinue))
            $support = Test-DockerSupport -SysInfo $sysInfo

            if (Test-DockerDaemon) {
                $selectedMode = "docker"
            }
            elseif ($dockerInstalled) {
                try {
                    $dockerState = Ensure-DockerReady
                    if ($dockerState -eq "OK") {
                        $selectedMode = "docker"
                    }
                }
                catch {
                    Write-Warn (Msg "warn_docker_failed_fallback" @($_.Exception.Message))
                    $selectedMode = "local"
                }
            }
            elseif (-not $support.Supported) {
                Write-Warn (Msg "warn_docker_unsupported" @($support.Reason))
                Write-Warn (Msg "warn_switching_to_local")
                $selectedMode = "local"
            }
            else {
                Write-Host (Msg "info_docker_supported" @($sysInfo.Caption))
                try {
                    $dockerState = Ensure-DockerReady -AllowInstall
                    if ($dockerState -eq "REBOOT_REQUIRED") {
                        Write-Warn (Msg "warn_docker_reboot_required")
                        if (-not $NoPause -and (-not [Console]::IsInputRedirected)) {
                            $choice = Read-Host (Msg "prompt_reboot_or_local")
                            if ($choice -match "^[Ll1]") {
                                $selectedMode = "local"
                            }
                            else {
                                Write-Host (Msg "info_reboot_and_restart") -ForegroundColor Yellow
                                exit 0
                            }
                        }
                        else {
                            $selectedMode = "local"
                        }
                    }
                    else {
                        $selectedMode = "docker"
                    }
                }
                catch {
                    Write-Warn (Msg "warn_docker_failed_fallback" @($_.Exception.Message))
                    $selectedMode = "local"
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
    }
    Write-Host (Msg "summary_log" @($LogFile))
    Write-Host ""

    if (-not $NoBrowser) {
        Start-Process $appUrl | Out-Null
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
    exit 1
}
finally {
    Restore-ProcessEnvVars -Saved $savedEnvVars
}
