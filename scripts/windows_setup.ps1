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

try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    [Console]::InputEncoding = [System.Text.Encoding]::UTF8
}
catch {
}
$OutputEncoding = [System.Text.Encoding]::UTF8

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
}
catch {
}

$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$StateDir = Join-Path $ProjectRoot ".flowdow"
$PidFile = Join-Path $StateDir "server.pid"
$ModeFile = Join-Path $StateDir "mode.txt"
$ServerOutLog = Join-Path $StateDir "server.out.log"
$ServerErrLog = Join-Path $StateDir "server.err.log"
$LogFile = Join-Path $env:TEMP "flowdow_windows_setup.log"
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)

$script:FallbackMessages = @{
    banner_title                  = "  Flowdow - Windows Setup and Launcher"
    log_location                  = "Setup log: {0}"
    step_check_folder             = "Checking project folder and permissions"
    err_temp_folder               = "Script was launched from a temporary folder ({0}). Extract the ZIP archive first (e.g. to C:\Flowdow) and run again."
    err_missing_file              = "Required file '{0}' was not found in {1}. Make sure the archive was extracted completely."
    err_no_write_access           = "No write permission in '{0}'. Move the project to a user folder (e.g. C:\Flowdow) or run as Administrator."
    ok_folder_checked             = "Project folder verified: {0}"
    step_select_mode              = "Selecting runtime mode (Docker / Local Python)"
    info_mode_forced_docker       = "Forced Docker mode (-Mode docker)."
    info_mode_forced_local        = "Forced Local Python + SQLite mode (-Mode local)."
    info_existing_local_mode      = "Existing local configuration (Python + SQLite) detected. Starting in Local Mode (use 'start_windows.bat -Mode docker' to switch to Docker)."
    info_docker_supported         = "System supports Docker Desktop ({0}). Checking Docker availability..."
    warn_docker_unsupported       = "Docker Desktop is not supported on this Windows build: {0}"
    warn_switching_to_local       = "Automatically switching to standalone Local Mode (Python + SQLite)."
    warn_docker_failed_fallback   = "Could not start with Docker ({0}). Automatically falling back to Local Mode (Python + SQLite)."
    reason_32bit                  = "32-bit Windows OS detected (Docker Desktop requires 64-bit Windows)."
    reason_server                 = "Windows Server edition detected (Docker Desktop requires Windows 10/11 client editions)."
    reason_old_os                 = "Windows version is older than Windows 10 (build {0})."
    reason_old_build              = "Windows 10 build ({0}) is below the minimum required for Docker Desktop / WSL 2 (19044+)."
    reason_no_virt                = "Hardware virtualization (VT-x / AMD-V / SVM) is disabled or unavailable."
    reason_low_disk               = "Insufficient free space on {0} ({1} GB free, at least 4 GB required for Docker)."
    step_docker_check             = "Checking Docker and WSL 2"
    step_docker_install           = "Installing Docker Desktop for Windows"
    info_wsl_checking             = "Checking WSL 2 subsystem..."
    warn_wsl_configuring          = "WSL 2 is not configured. Trying to install/update WSL..."
    warn_wsl_exit                 = "wsl --install exited with code {0}."
    warn_uac_cancelled            = "Installation was cancelled in UAC or admin rights are unavailable."
    info_winget_docker            = "Trying to install Docker Desktop via winget..."
    ok_winget_docker              = "Docker Desktop installed via winget."
    warn_winget_docker_fail       = "winget install failed (exit code {0}). Downloading official installer..."
    info_downloading_docker       = "Downloading Docker Desktop ({0}) from {1} ..."
    info_running_docker_installer = "Running Docker Desktop installer (confirm UAC if prompted)..."
    warn_docker_reboot_required   = "Docker Desktop installed, but Windows needs a reboot to activate WSL 2."
    prompt_reboot_or_local        = "Choose: [L] Launch now in Local Mode (Python + SQLite, no reboot) or [Enter] Exit and reboot"
    info_reboot_and_restart       = "Reboot Windows and run start_windows.bat again."
    err_docker_installer_code     = "Docker Desktop installer failed with exit code {0}."
    ok_docker_installed           = "Docker Desktop installed successfully."
    err_docker_cli_missing        = "The 'docker' command is still unavailable after installation."
    err_docker_compose_missing    = "Docker Compose v2 is unavailable."
    err_docker_exe_missing        = "Docker Engine is not running and Docker Desktop.exe was not found."
    info_starting_docker_desktop  = "Starting Docker Desktop..."
    warn_docker_accept_license    = "If Docker Desktop asks to Accept its license agreement, confirm it on screen."
    err_docker_early_exit         = "Docker Desktop closed or failed to initialize Engine."
    err_docker_timeout            = "Docker Engine did not start within {0} seconds."
    ok_docker_ready               = "Docker Engine is ready."
    ok_env_created                = "Created .env from .env.example."
    ok_env_found                  = "Found existing .env file."
    ok_env_postgres               = "Configured DB_ENGINE=django.db.backends.postgresql for Docker stack."
    ok_env_sqlite                 = "Configured DB_ENGINE=django.db.backends.sqlite3 for Local Mode."
    ok_env_secret                 = "Generated a strong SECRET_KEY in .env."
    ok_env_debug_local            = "Enabled DEBUG=True for local HTTP access."
    step_ports_check              = "Checking container and port conflicts"
    err_container_other_dir       = "Container '{0}' already exists for another directory ({1}). Stop it there with 'docker compose down' first."
    err_no_free_port              = "Could not find a free port in range {0}..{1}."
    warn_web_port_busy            = "Port {0} is busy. Switching Flowdow to port {1}."
    warn_db_port_busy             = "Port {0} is busy. Binding Docker DB to 127.0.0.1:{1}."
    ok_web_port                   = "Web interface port: {0}."
    step_docker_up                = "Building and starting Flowdow containers (PostgreSQL + Web)"
    info_docker_first_build       = "First run downloads images and installs packages (usually 2-5 minutes)..."
    err_docker_compose_up         = "'docker compose up -d --build' failed with exit code {0}."
    step_wait_healthy             = "Waiting for database and Flowdow server"
    ok_app_healthy                = "Flowdow server is ready ({0})."
    err_container_exited          = "Container flowdow-web exited with an error. See {0}."
    err_app_timeout               = "Application did not respond at {0} within {1} seconds."
    step_migrations               = "Applying and verifying database migrations"
    err_migrations                = "Migration failed: {0}"
    ok_migrations                 = "Database and migrations are up to date."
    step_admin_check              = "Checking administrator account"
    ok_admin_exists               = "Administrator account already exists."
    warn_admin_skipped            = "Administrator not found (skipped). Create manually: {0}"
    info_create_admin_header      = "First run: create the Flowdow administrator account."
    prompt_admin_user             = "Admin username [default: admin]"
    prompt_admin_email            = "Email [default: admin@flowdow.local]"
    prompt_admin_pass1            = "Password (minimum 8 characters)"
    prompt_admin_pass2            = "Confirm password"
    warn_pass_empty               = "Password cannot be empty."
    warn_pass_mismatch            = "Passwords do not match. Try again."
    ok_admin_created              = "Administrator '{0}' created (role: ADMIN)."
    warn_pass_validation          = "Password validation failed: {0}"
    err_admin_create              = "Failed to create administrator: {0}"
    step_python_check             = "Checking and preparing Python 3.12+ for Local Mode"
    err_windows_too_old_for_py312 = "Windows version ({0}) is unsupported by Python 3.12+ (Windows 8.1 / Server 2012 R2 or newer required)."
    ok_python_found               = "Found compatible Python {0}: {1}"
    info_python_installing        = "Python 3.12+ with venv support not found. Installing Python 3.12..."
    info_winget_python            = "Trying to install Python 3.12 via winget..."
    warn_winget_python_fail       = "winget Python install failed (exit code {0}). Downloading from python.org..."
    info_downloading_python       = "Downloading Python {0} ({1}) from {2} ..."
    info_running_python_installer = "Installing Python 3.12 silently (15-40 seconds)..."
    err_python_installer_failed   = "Python installer failed with exit code {0}."
    err_python_still_missing      = "Python 3.12+ was not found after installation."
    step_venv_setup               = "Setting up virtual environment (.venv) and dependencies"
    info_venv_creating            = "Creating Python virtual environment (.venv)..."
    warn_venv_recreating          = "Existing .venv is invalid or from another OS. Recreating .venv..."
    err_venv_create               = "Failed to create .venv: {0}"
    ok_deps_already_installed     = "All Python dependencies are already installed in .venv."
    info_deps_installing          = "Installing Flowdow dependencies..."
    err_deps_install              = "Failed to install Python dependencies (exit code {0}). See {1}."
    ok_deps_installed             = "Python dependencies installed successfully."
    step_local_server_start       = "Starting local Flowdow web server"
    ok_already_running            = "Flowdow server is already running at {0}."
    err_local_server_exited       = "Local server exited prematurely (code {0}). Error: {1}"
    ok_success_banner             = "  Flowdow is up and running! ({0})"
    mode_label_docker             = "Docker + PostgreSQL"
    mode_label_local              = "Local Python + SQLite"
    summary_url                   = "  Web interface:       {0}"
    summary_users                 = "  Users and roles:     {0}/accounts/users/"
    summary_audit                 = "  Audit log:           {0}/audit/"
    summary_stop_docker           = "  Stop server:         stop_windows.bat (or docker compose down)"
    summary_stop_local            = "  Stop server:         stop_windows.bat"
    summary_log                   = "  Setup log:           {0}"
    summary_server_log            = "  Server log:          {0}"
    prompt_finish                 = "Press Enter to close this window (Flowdow keeps running in the background)"
    step_stop                     = "Stopping Flowdow server"
    ok_stopped_docker             = "Flowdow Docker containers stopped."
    ok_stopped_local              = "Local Flowdow server stopped (PID {0})."
    info_nothing_running          = "No active Flowdow server was found for this folder."
    err_hints_title               = "Common causes and solutions:"
    err_hint_1                    = "  1. Check internet connectivity for first-time package or image downloads."
    err_hint_2                    = "  2. Check proxy/antivirus access to python.org and pypi.org."
    err_hint_3                    = "  3. Force a mode explicitly: start_windows.bat -Mode local (or -Mode docker)."
    err_hint_4                    = "  4. Full setup log saved to: {0}"
}

function Load-Messages {
    param([string]$Language)
    $map = @{}
    foreach ($k in $script:FallbackMessages.Keys) {
        $map[$k] = $script:FallbackMessages[$k]
    }
    $msgFile = Join-Path $PSScriptRoot "windows_setup_messages.json"
    if (Test-Path $msgFile) {
        try {
            $raw = [System.IO.File]::ReadAllText($msgFile, [System.Text.Encoding]::UTF8)
            $parsed = $raw | ConvertFrom-Json
            $langObj = $null
            if ($parsed.PSObject.Properties[$Language]) {
                $langObj = $parsed.$Language
            }
            elseif ($parsed.PSObject.Properties["en"]) {
                $langObj = $parsed.en
            }
            if ($null -ne $langObj) {
                foreach ($prop in $langObj.PSObject.Properties) {
                    $map[$prop.Name] = [string]$prop.Value
                }
            }
        }
        catch {
        }
    }
    return $map
}

$script:Messages = Load-Messages -Language $Lang

function Msg {
    param(
        [string]$Key,
        [object[]]$Args = @()
    )
    $template = $script:Messages[$Key]
    if ([string]::IsNullOrEmpty($template)) {
        $template = $Key
    }
    if ($null -ne $Args -and $Args.Count -gt 0) {
        return ($template -f $Args)
    }
    return $template
}

function Write-Log {
    param([string]$Message)
    try {
        $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
        [System.IO.File]::AppendAllText($LogFile, "[$ts] $Message`r`n", $Utf8NoBom)
    }
    catch {
    }
}

function Write-Step {
    param([string]$Message)
    Write-Log "STEP: $Message"
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Log "OK: $Message"
    Write-Host "[OK] $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Log "WARN: $Message"
    Write-Host "[!] $Message" -ForegroundColor Yellow
}

function Write-Err {
    param([string]$Message)
    Write-Log "ERROR: $Message"
    Write-Host "[ERROR] $Message" -ForegroundColor Red
}

function Invoke-NativeQuiet {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @()
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        return [PSCustomObject]@{
            ExitCode = [int]$code
            Output   = ($output | Out-String).Trim()
        }
    }
    catch {
        return [PSCustomObject]@{
            ExitCode = 1
            Output   = $_.Exception.Message
        }
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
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

function Get-EffectiveArch {
    if (-not [Environment]::Is64BitOperatingSystem) {
        return "x86"
    }
    $arch = $env:PROCESSOR_ARCHITEW6432
    if ([string]::IsNullOrWhiteSpace($arch)) {
        $arch = $env:PROCESSOR_ARCHITECTURE
    }
    if ($arch -eq "ARM64") {
        return "arm64"
    }
    return "amd64"
}

function Refresh-SessionPath {
    $seen = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::OrdinalIgnoreCase)
    $parts = New-Object System.Collections.Generic.List[string]
    foreach ($raw in @(
        [Environment]::GetEnvironmentVariable("Path", "Machine"),
        [Environment]::GetEnvironmentVariable("Path", "User"),
        $env:Path
    )) {
        if ([string]::IsNullOrWhiteSpace($raw)) { continue }
        foreach ($entry in ($raw -split ";")) {
            $trimmed = $entry.Trim()
            if (-not [string]::IsNullOrWhiteSpace($trimmed)) {
                $expanded = [Environment]::ExpandEnvironmentVariables($trimmed)
                if ($seen.Add($expanded)) {
                    $parts.Add($expanded)
                }
            }
        }
    }

    $extraDirs = @(
        (Join-Path $env:ProgramFiles "Docker\Docker\resources\bin"),
        (Join-Path $env:LocalAppData "Programs\Python\Python312"),
        (Join-Path $env:LocalAppData "Programs\Python\Python312\Scripts"),
        (Join-Path $env:LocalAppData "Programs\Python\Python313"),
        (Join-Path $env:LocalAppData "Programs\Python\Python313\Scripts")
    )
    foreach ($dir in $extraDirs) {
        if ($dir -and (Test-Path $dir) -and $seen.Add($dir)) {
            $parts.Add($dir)
        }
    }
    $env:Path = ($parts -join ";")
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

function Test-PortListening {
    param([int]$Port)
    $getNetTcp = Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue
    if ($null -ne $getNetTcp) {
        $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($null -ne $listeners) { return $true }
        return $false
    }
    foreach ($addr in @([System.Net.IPAddress]::Loopback, [System.Net.IPAddress]::Any)) {
        $listener = $null
        try {
            $listener = New-Object System.Net.Sockets.TcpListener($addr, $Port)
            $listener.Start()
            $listener.Stop()
        }
        catch {
            return $true
        }
    }
    return $false
}

function Find-FreePort {
    param(
        [int]$StartPort,
        [int]$EndPort
    )
    for ($p = $StartPort; $p -le $EndPort; $p++) {
        if (-not (Test-PortListening -Port $p)) {
            return $p
        }
    }
    throw (Msg "err_no_free_port" @($StartPort, $EndPort))
}

function Test-FlowdowHealthEndpoint {
    param([int]$Port)
    $healthUrl = "http://127.0.0.1:$Port/health/"
    try {
        $resp = Invoke-WebRequest -Uri $healthUrl -TimeoutSec 3 -UseBasicParsing
        if ($resp.StatusCode -eq 200) {
            $content = [string]$resp.Content
            if ($content -match '"status"\s*:\s*"healthy"' -and $content -match '"database"') {
                return $true
            }
        }
    }
    catch {
    }
    return $false
}

function Get-LiveLocalServerPid {
    if (-not (Test-Path $PidFile)) { return $null }
    $raw = ""
    try {
        $raw = ([System.IO.File]::ReadAllText($PidFile, $Utf8NoBom)).Trim()
    }
    catch {
        return $null
    }
    $parsedPid = 0
    if (-not [int]::TryParse($raw, [ref]$parsedPid) -or $parsedPid -le 0) {
        return $null
    }

    $proc = Get-Process -Id $parsedPid -ErrorAction SilentlyContinue
    if ($null -eq $proc -or $proc.HasExited) {
        return $null
    }

    try {
        $wmiProc = Get-CimInstance -ClassName Win32_Process -Filter "ProcessId = $parsedPid" -ErrorAction SilentlyContinue
        if ($null -ne $wmiProc -and -not [string]::IsNullOrWhiteSpace($wmiProc.CommandLine)) {
            if ($wmiProc.CommandLine -like "*manage.py*runserver*") {
                return $parsedPid
            }
            return $null
        }
    }
    catch {
    }
    return $parsedPid
}

function New-RandomSecretKey {
    $bytes = New-Object byte[] 48
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $rng.GetBytes($bytes)
    }
    finally {
        $rng.Dispose()
    }
    return ([Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_").TrimEnd("="))
}

function Get-EnvValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [string]$Default = ""
    )
    if (-not (Test-Path $EnvPath)) { return $Default }
    $lines = [System.IO.File]::ReadAllLines($EnvPath, [System.Text.Encoding]::UTF8)
    foreach ($line in $lines) {
        if ($line -match "^\s*#") { continue }
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=\s*(.*)$") {
            return $matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return $Default
}

function Set-EnvValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [string]$Value
    )
    $lines = @()
    if (Test-Path $EnvPath) {
        $lines = [System.IO.File]::ReadAllLines($EnvPath, [System.Text.Encoding]::UTF8)
    }
    $updated = $false
    $newLines = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=") {
            $newLines.Add("$Key=$Value")
            $updated = $true
        }
        else {
            $newLines.Add($line)
        }
    }
    if (-not $updated) {
        $newLines.Add("$Key=$Value")
    }
    [System.IO.File]::WriteAllText($EnvPath, (($newLines -join "`n") + "`n"), $Utf8NoBom)
}

function Ensure-EnvironmentFile {
    param([string]$RuntimeMode)

    $envPath = Join-Path $ProjectRoot ".env"
    $examplePath = Join-Path $ProjectRoot ".env.example"

    if (-not (Test-Path $envPath)) {
        if (-not (Test-Path $examplePath)) {
            throw (Msg "err_missing_file" @(".env.example", $ProjectRoot))
        }
        $raw = [System.IO.File]::ReadAllText($examplePath, [System.Text.Encoding]::UTF8)
        [System.IO.File]::WriteAllText($envPath, $raw.Replace("`r`n", "`n"), $Utf8NoBom)
        Write-Ok (Msg "ok_env_created")
    }
    else {
        $raw = [System.IO.File]::ReadAllText($envPath, [System.Text.Encoding]::UTF8)
        if ($raw.Contains("`r`n")) {
            [System.IO.File]::WriteAllText($envPath, $raw.Replace("`r`n", "`n"), $Utf8NoBom)
        }
        Write-Ok (Msg "ok_env_found")
    }

    $dbEngine = Get-EnvValue -EnvPath $envPath -Key "DB_ENGINE"
    if ($RuntimeMode -eq "docker") {
        if ([string]::IsNullOrWhiteSpace($dbEngine) -or ($dbEngine -like "*sqlite*")) {
            Set-EnvValue -EnvPath $envPath -Key "DB_ENGINE" -Value "django.db.backends.postgresql"
            Write-Ok (Msg "ok_env_postgres")
        }
    }
    else {
        $dbHost = Get-EnvValue -EnvPath $envPath -Key "DB_HOST" -Default "localhost"
        $dbPortRaw = Get-EnvValue -EnvPath $envPath -Key "DB_PORT" -Default "5432"
        $dbPort = 5432
        [void][int]::TryParse($dbPortRaw, [ref]$dbPort)
        $localPgRunning = (($dbHost -in @("localhost", "127.0.0.1")) -and (Test-PortListening -Port $dbPort))

        if ([string]::IsNullOrWhiteSpace($dbEngine) -or (($dbEngine -like "*postgresql*") -and (-not $localPgRunning))) {
            Set-EnvValue -EnvPath $envPath -Key "DB_ENGINE" -Value "django.db.backends.sqlite3"
            Write-Ok (Msg "ok_env_sqlite")
        }
        $dbName = Get-EnvValue -EnvPath $envPath -Key "DB_NAME"
        if ([string]::IsNullOrWhiteSpace($dbName)) {
            Set-EnvValue -EnvPath $envPath -Key "DB_NAME" -Value "flowdow"
        }
        $debugVal = (Get-EnvValue -EnvPath $envPath -Key "DEBUG").ToLowerInvariant()
        if ($debugVal -notin @("true", "1", "yes", "on")) {
            Set-EnvValue -EnvPath $envPath -Key "DEBUG" -Value "True"
            Write-Ok (Msg "ok_env_debug_local")
        }
    }

    $allowedHosts = Get-EnvValue -EnvPath $envPath -Key "ALLOWED_HOSTS"
    if ([string]::IsNullOrWhiteSpace($allowedHosts)) {
        Set-EnvValue -EnvPath $envPath -Key "ALLOWED_HOSTS" -Value "localhost,127.0.0.1"
    }
    elseif (($allowedHosts -notmatch "(^|,)\s*127\.0\.0\.1\s*(,|$)") -or ($allowedHosts -notmatch "(^|,)\s*localhost\s*(,|$)")) {
        Set-EnvValue -EnvPath $envPath -Key "ALLOWED_HOSTS" -Value "$allowedHosts,localhost,127.0.0.1"
    }

    $secret = Get-EnvValue -EnvPath $envPath -Key "SECRET_KEY"
    $insecureList = @(
        "",
        "change-this-in-production-to-a-secure-random-key-with-min-50-characters",
        "flowdow-dev-secret-key-insecure-replace-in-production-min-50-chars-here",
        "django-insecure-change-me"
    )
    if (($insecureList -contains $secret) -or ($secret.Length -lt 50)) {
        $generated = New-RandomSecretKey
        Set-EnvValue -EnvPath $envPath -Key "SECRET_KEY" -Value $generated
        Write-Ok (Msg "ok_env_secret")
    }

    return $envPath
}

function Sync-EnvVarsFromDotEnv {
    param([string]$EnvPath)
    if (-not (Test-Path $EnvPath)) { return }
    foreach ($key in @("DEBUG", "SECRET_KEY", "ALLOWED_HOSTS", "DB_ENGINE", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT", "MEDIA_ROOT", "STATIC_ROOT")) {
        $val = Get-EnvValue -EnvPath $EnvPath -Key $key
        if (-not [string]::IsNullOrWhiteSpace($val)) {
            [Environment]::SetEnvironmentVariable($key, $val, "Process")
        }
    }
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
        $wgRes = Invoke-NativeQuiet -FilePath "winget" -Arguments @(
            "install", "--id", "Docker.DockerDesktop", "-e",
            "--accept-package-agreements", "--accept-source-agreements", "--silent"
        )
        Write-Log "winget docker exit=$($wgRes.ExitCode) out=$($wgRes.Output)"
        if ($wgRes.ExitCode -eq 0) {
            $installed = $true
            Write-Ok (Msg "ok_winget_docker")
        }
        else {
            Write-Warn (Msg "warn_winget_docker_fail" @($wgRes.ExitCode))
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
        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -UseBasicParsing

        Write-Host (Msg "info_running_docker_installer")
        try {
            $proc = Start-Process -FilePath $installerPath -ArgumentList "install", "--accept-license" -Verb RunAs -Wait -PassThru
        }
        catch {
            throw (Msg "warn_uac_cancelled")
        }

        if ($proc.ExitCode -eq 3010) {
            return "REBOOT_REQUIRED"
        }
        if ($proc.ExitCode -ne 0) {
            throw (Msg "err_docker_installer_code" @($proc.ExitCode))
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
        Start-Process -FilePath $dockerExe | Out-Null
        Write-Warn (Msg "warn_docker_accept_license")

        $timeoutSec = 180
        $elapsed = 0
        while (-not (Test-DockerDaemon)) {
            if ($elapsed -ge 20) {
                $ddProc = Get-Process -Name "Docker Desktop" -ErrorAction SilentlyContinue
                $backendProc = Get-Process -Name "com.docker.backend" -ErrorAction SilentlyContinue
                if ($null -eq $ddProc -and $null -eq $backendProc) {
                    Write-Host ""
                    throw (Msg "err_docker_early_exit")
                }
            }
            if ($elapsed -ge $timeoutSec) {
                $wslStatus = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
                Write-Log "WSL status on timeout: $($wslStatus.Output)"
                Write-Host ""
                throw (Msg "err_docker_timeout" @($timeoutSec))
            }
            Start-Sleep -Seconds 3
            $elapsed += 3
            Write-Host "." -NoNewline
        }
        Write-Host ""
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
    $elapsed = 0

    while ($elapsed -lt $timeoutSec) {
        if (Test-FlowdowHealthEndpoint -Port $AppPort) {
            Write-Host ""
            Write-Ok (Msg "ok_app_healthy" @($healthUrl))
            return
        }
        $state = Invoke-NativeQuiet -FilePath "docker" -Arguments @("inspect", "-f", "{{.State.Status}}", "flowdow-web")
        if ($state.ExitCode -eq 0 -and $state.Output -eq "exited") {
            Write-Host ""
            $logs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
            Write-Log $logs.Output
            Write-Host $logs.Output
            throw (Msg "err_container_exited" @($LogFile))
        }
        Start-Sleep -Seconds 3
        $elapsed += 3
        Write-Host "." -NoNewline
    }

    Write-Host ""
    $tailLogs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
    Write-Log $tailLogs.Output
    Write-Host $tailLogs.Output
    throw (Msg "err_app_timeout" @($healthUrl, $timeoutSec))
}

function Ensure-AdminAccount {
    param(
        [ValidateSet("docker", "local")]
        [string]$RuntimeMode,
        [string]$PythonExe = ""
    )

    Write-Step (Msg "step_admin_check")

    $checkPyRaw = @"
import os, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()
from django.contrib.auth import get_user_model
U = get_user_model()
has_admin = U.objects.filter(is_active=True, is_superuser=True).exists() or U.objects.filter(is_active=True, role='ADMIN').exists()
print('YES' if has_admin else 'NO')
"@.Replace("`r`n", "`n")
    $checkB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($checkPyRaw))
    $checkRunner = "import base64; exec(base64.b64decode('$checkB64').decode('utf-8'))"

    if ($RuntimeMode -eq "docker") {
        $checkRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "exec", "-T", "web", "python", "-c", $checkRunner)
    }
    else {
        $checkRes = Invoke-NativeQuiet -FilePath $PythonExe -Arguments @("-c", $checkRunner)
    }

    if ($checkRes.ExitCode -eq 0 -and $checkRes.Output -match "YES") {
        Write-Ok (Msg "ok_admin_exists")
        return
    }

    $manualHint = if ($RuntimeMode -eq "docker") {
        "docker compose exec web python manage.py createsuperuser"
    }
    else {
        ".venv\Scripts\python.exe manage.py createsuperuser"
    }

    if ($SkipAdminPrompt -or [Console]::IsInputRedirected) {
        Write-Warn (Msg "warn_admin_skipped" @($manualHint))
        return
    }

    Write-Host ""
    Write-Host (Msg "info_create_admin_header") -ForegroundColor Yellow

    $createPyRaw = @"
import base64, json, os, sys, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
raw_in = sys.stdin.read().strip()
payload = json.loads(base64.b64decode(raw_in).decode('utf-8'))
User = get_user_model()
if User.objects.filter(username=payload['username']).exists():
    print('USERNAME_EXISTS')
    sys.exit(3)
candidate = User(username=payload['username'], email=payload['email'], role='ADMIN')
try:
    validate_password(payload['password'], user=candidate)
except ValidationError as exc:
    print('VALIDATION_ERROR:' + ' '.join(exc.messages))
    sys.exit(2)
User.objects.create_superuser(
    username=payload['username'],
    email=payload['email'],
    password=payload['password'],
    role='ADMIN',
)
print('CREATED_OK')
"@.Replace("`r`n", "`n")
    $createB64 = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($createPyRaw))
    $createRunner = "import base64; exec(base64.b64decode('$createB64').decode('utf-8'))"

    $username = Read-Host (Msg "prompt_admin_user")
    if ([string]::IsNullOrWhiteSpace($username)) { $username = "admin" }

    $email = Read-Host (Msg "prompt_admin_email")
    if ([string]::IsNullOrWhiteSpace($email)) { $email = "admin@flowdow.local" }

    while ($true) {
        $sec1 = Read-Host (Msg "prompt_admin_pass1") -AsSecureString
        $sec2 = Read-Host (Msg "prompt_admin_pass2") -AsSecureString
        $bstr1 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec1)
        $bstr2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec2)
        try {
            $pass1 = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr1)
            $pass2 = [Runtime.InteropServices.Marshal]::PtrToStringAuto($bstr2)
        }
        finally {
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr1)
            [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr2)
        }

        if ([string]::IsNullOrEmpty($pass1)) {
            Write-Warn (Msg "warn_pass_empty")
            continue
        }
        if ($pass1 -ne $pass2) {
            Write-Warn (Msg "warn_pass_mismatch")
            continue
        }

        $jsonPayload = (@{ username = $username.Trim(); email = $email.Trim(); password = $pass1 } | ConvertTo-Json -Compress)
        $b64Payload = [Convert]::ToBase64String([System.Text.Encoding]::UTF8.GetBytes($jsonPayload))

        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            if ($RuntimeMode -eq "docker") {
                $resOut = ($b64Payload | & docker compose exec -T web python -c $createRunner 2>&1) | Out-String
            }
            else {
                $resOut = ($b64Payload | & $PythonExe -c $createRunner 2>&1) | Out-String
            }
            $resCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $prevPref
        }

        if ($resCode -eq 0 -and $resOut -match "CREATED_OK") {
            Write-Ok (Msg "ok_admin_created" @($username.Trim()))
            break
        }
        elseif ($resOut -match "USERNAME_EXISTS") {
            Write-Warn (Msg "warn_pass_validation" @("Username '$($username.Trim())' already exists."))
            $username = Read-Host (Msg "prompt_admin_user")
            if ([string]::IsNullOrWhiteSpace($username)) { $username = "admin" }
        }
        elseif ($resOut -match "VALIDATION_ERROR:(.+)") {
            Write-Warn (Msg "warn_pass_validation" @($matches[1].Trim()))
        }
        else {
            throw (Msg "err_admin_create" @($resOut))
        }
    }
}

function Test-PythonCandidate {
    param(
        [string]$ExePath,
        [string[]]$PrefixArgs = @()
    )
    if ([string]::IsNullOrWhiteSpace($ExePath)) { return $null }
    if ($ExePath -like "*\Microsoft\WindowsApps\*") { return $null }
    if ((Split-Path $ExePath -Leaf) -and ($ExePath -match "[\\/]") -and (-not (Test-Path $ExePath))) {
        return $null
    }

    $probeCode = "import sys, venv, ensurepip, ssl, sqlite3; print('{0}.{1}.{2}|{3}'.format(sys.version_info[0], sys.version_info[1], sys.version_info[2], sys.executable))"
    $args = @()
    if ($null -ne $PrefixArgs) { $args += $PrefixArgs }
    $args += @("-c", $probeCode)

    $res = Invoke-NativeQuiet -FilePath $ExePath -Arguments $args
    if ($res.ExitCode -ne 0 -or [string]::IsNullOrWhiteSpace($res.Output)) {
        return $null
    }

    $line = ($res.Output -split "`r?`n" | Select-Object -Last 1).Trim()
    if ($line -match "^(\d+)\.(\d+)\.(\d+)\|(.+)$") {
        $maj = [int]$matches[1]
        $min = [int]$matches[2]
        $realExe = $matches[4].Trim()
        if ($realExe -like "*\Microsoft\WindowsApps\*") { return $null }
        if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 12)) {
            return [PSCustomObject]@{
                Version    = "$maj.$min.$($matches[3])"
                Major      = $maj
                Minor      = $min
                Executable = $realExe
            }
        }
    }
    return $null
}

function Find-Python312 {
    $candidates = New-Object System.Collections.Generic.List[object]

    $venvPy = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    if (Test-Path $venvPy) {
        $found = Test-PythonCandidate -ExePath $venvPy
        if ($null -ne $found) { return $found }
    }

    $pyLauncher = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($null -ne $pyLauncher) {
        foreach ($verFlag in @("-3.12", "-3.13", "-3")) {
            $found = Test-PythonCandidate -ExePath $pyLauncher.Source -PrefixArgs @($verFlag)
            if ($null -ne $found) { $candidates.Add($found) }
        }
    }

    $knownDirs = @(
        (Join-Path $env:LocalAppData "Programs\Python"),
        (Join-Path $env:ProgramFiles "Python312"),
        (Join-Path $env:ProgramFiles "Python313"),
        $env:ProgramFiles,
        "C:\Python312",
        "C:\Python313"
    )
    foreach ($baseDir in $knownDirs) {
        if ([string]::IsNullOrWhiteSpace($baseDir) -or (-not (Test-Path $baseDir))) { continue }
        $directPy = Join-Path $baseDir "python.exe"
        if (Test-Path $directPy) {
            $found = Test-PythonCandidate -ExePath $directPy
            if ($null -ne $found) { $candidates.Add($found) }
        }
        $subDirs = Get-ChildItem -Path $baseDir -Directory -Filter "Python31*" -ErrorAction SilentlyContinue
        foreach ($sd in $subDirs) {
            $subPy = Join-Path $sd.FullName "python.exe"
            if (Test-Path $subPy) {
                $found = Test-PythonCandidate -ExePath $subPy
                if ($null -ne $found) { $candidates.Add($found) }
            }
        }
    }

    foreach ($cmdName in @("python.exe", "python3.exe")) {
        $cmds = Get-Command $cmdName -All -ErrorAction SilentlyContinue
        foreach ($c in $cmds) {
            if ($c.Source -and ($c.Source -notlike "*\Microsoft\WindowsApps\*")) {
                $found = Test-PythonCandidate -ExePath $c.Source
                if ($null -ne $found) { $candidates.Add($found) }
            }
        }
    }

    if ($candidates.Count -eq 0) { return $null }

    $preferred = $candidates | Where-Object { $_.Minor -in @(12, 13) } | Select-Object -First 1
    if ($null -ne $preferred) { return $preferred }
    return ($candidates | Select-Object -First 1)
}

function Ensure-Python312 {
    param([object]$SysInfo)

    Write-Step (Msg "step_python_check")
    Refresh-SessionPath

    if ($SysInfo.Major -lt 6 -or ($SysInfo.Major -eq 6 -and $SysInfo.Minor -lt 3)) {
        throw (Msg "err_windows_too_old_for_py312" @($SysInfo.Caption))
    }

    $found = Find-Python312
    if ($null -ne $found) {
        Write-Ok (Msg "ok_python_found" @($found.Version, $found.Executable))
        return $found.Executable
    }

    Write-Host (Msg "info_python_installing")

    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($null -ne $winget) {
        Write-Host (Msg "info_winget_python")
        $wgRes = Invoke-NativeQuiet -FilePath "winget" -Arguments @(
            "install", "--id", "Python.Python.3.12", "-e", "--scope", "user",
            "--accept-package-agreements", "--accept-source-agreements", "--silent"
        )
        Write-Log "winget python exit=$($wgRes.ExitCode) out=$($wgRes.Output)"
        if ($wgRes.ExitCode -ne 0) {
            Write-Warn (Msg "warn_winget_python_fail" @($wgRes.ExitCode))
        }
        Refresh-SessionPath
        $found = Find-Python312
        if ($null -ne $found) {
            Write-Ok (Msg "ok_python_found" @($found.Version, $found.Executable))
            return $found.Executable
        }
    }

    $pyVer = "3.12.10"
    $arch = Get-EffectiveArch
    $installerName = switch ($arch) {
        "arm64" { "python-$pyVer-arm64.exe" }
        "x86" { "python-$pyVer.exe" }
        default { "python-$pyVer-amd64.exe" }
    }
    $downloadUrl = "https://www.python.org/ftp/python/$pyVer/$installerName"
    $installerPath = Join-Path $env:TEMP $installerName

    Write-Host (Msg "info_downloading_python" @($pyVer, $arch, $downloadUrl))
    Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -UseBasicParsing

    Write-Host (Msg "info_running_python_installer")
    $proc = Start-Process -FilePath $installerPath -ArgumentList @(
        "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_pip=1", "Include_launcher=0", "Include_test=0"
    ) -Wait -PassThru

    if ($proc.ExitCode -ne 0) {
        throw (Msg "err_python_installer_failed" @($proc.ExitCode))
    }

    Refresh-SessionPath
    $found = Find-Python312
    if ($null -eq $found) {
        throw (Msg "err_python_still_missing")
    }

    Write-Ok (Msg "ok_python_found" @($found.Version, $found.Executable))
    return $found.Executable
}

function Ensure-LocalEnvironmentAndDeps {
    param(
        [string]$BasePython,
        [string]$EnvPath
    )

    Write-Step (Msg "step_venv_setup")
    $venvDir = Join-Path $ProjectRoot ".venv"
    $venvPython = Join-Path $venvDir "Scripts\python.exe"

    $needCreateVenv = $false
    if (-not (Test-Path $venvPython)) {
        $needCreateVenv = $true
        if (Test-Path $venvDir) {
            Write-Warn (Msg "warn_venv_recreating")
            Remove-Item -Path $venvDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        else {
            Write-Host (Msg "info_venv_creating")
        }
    }
    else {
        $venvProbe = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-c", "import sys; assert sys.version_info >= (3, 12)")
        if ($venvProbe.ExitCode -ne 0) {
            Write-Warn (Msg "warn_venv_recreating")
            Remove-Item -Path $venvDir -Recurse -Force -ErrorAction SilentlyContinue
            $needCreateVenv = $true
        }
    }

    if ($needCreateVenv) {
        $mkRes = Invoke-NativeQuiet -FilePath $BasePython -Arguments @("-m", "venv", $venvDir)
        if ($mkRes.ExitCode -ne 0 -or (-not (Test-Path $venvPython))) {
            throw (Msg "err_venv_create" @($mkRes.Output))
        }
    }

    $pipCheck = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-m", "pip", "--version")
    if ($pipCheck.ExitCode -ne 0) {
        [void](Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-m", "ensurepip", "--upgrade"))
    }

    $dbEngine = Get-EnvValue -EnvPath $EnvPath -Key "DB_ENGINE"
    $needsPostgresDriver = ($dbEngine -like "*postgresql*")

    $importCheck = "import django, whitenoise, dotenv, docxtpl, openpyxl, rest_framework; assert (5, 1) <= django.VERSION[:2] < (5, 2)"
    if ($needsPostgresDriver) {
        $importCheck += "; import psycopg"
    }

    $depsCheck = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-c", $importCheck)
    if ($depsCheck.ExitCode -eq 0) {
        Write-Ok (Msg "ok_deps_already_installed")
        return $venvPython
    }

    Write-Host (Msg "info_deps_installing")
    $packages = @(
        "Django>=5.1,<5.2",
        "whitenoise>=6.8,<7.0",
        "python-dotenv>=1.0.0",
        "docxtpl>=0.16.0",
        "openpyxl>=3.1.0",
        "djangorestframework>=3.15.0"
    )
    if ($needsPostgresDriver) {
        $packages += "psycopg[binary]>=3.2.0"
    }

    $pipArgs = @("-m", "pip", "install", "--prefer-binary", "--disable-pip-version-check")
    $wheelhouse = Join-Path $ProjectRoot "wheelhouse"
    if (Test-Path $wheelhouse) {
        $pipArgs += @("--find-links", $wheelhouse)
    }
    $pipArgs += $packages

    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $venvPython @pipArgs
        $pipCode = $LASTEXITCODE
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
    Write-Log "pip install exited with code $pipCode"

    if ($pipCode -ne 0) {
        throw (Msg "err_deps_install" @($pipCode, $LogFile))
    }

    Write-Ok (Msg "ok_deps_installed")
    return $venvPython
}

function Start-LocalFlowdowServer {
    param(
        [string]$VenvPython,
        [string]$EnvPath
    )

    if (-not (Test-Path $StateDir)) {
        New-Item -ItemType Directory -Path $StateDir -Force | Out-Null
    }
    foreach ($subDir in @("media", "staticfiles")) {
        $fullSub = Join-Path $ProjectRoot $subDir
        if (-not (Test-Path $fullSub)) {
            New-Item -ItemType Directory -Path $fullSub -Force | Out-Null
        }
    }

    Write-Step (Msg "step_migrations")
    $migRes = Invoke-NativeQuiet -FilePath $VenvPython -Arguments @("manage.py", "migrate", "--noinput")
    Write-Log $migRes.Output
    if ($migRes.ExitCode -ne 0) {
        throw (Msg "err_migrations" @($migRes.Output))
    }
    Write-Ok (Msg "ok_migrations")

    Ensure-AdminAccount -RuntimeMode "local" -PythonExe $VenvPython

    Write-Step (Msg "step_local_server_start")
    $appPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Default "8000"
    $appPort = 8000
    [void][int]::TryParse($appPortRaw, [ref]$appPort)

    $existingPid = Get-LiveLocalServerPid
    if ($null -ne $existingPid -and (Test-FlowdowHealthEndpoint -Port $appPort)) {
        Write-Ok (Msg "ok_already_running" @("http://127.0.0.1:$appPort"))
        return $appPort
    }

    if ($null -ne $existingPid) {
        Stop-Process -Id $existingPid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Seconds 1
    }
    if (Test-Path $PidFile) {
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    }

    if (Test-PortListening -Port $appPort) {
        $freePort = Find-FreePort -StartPort 8001 -EndPort 8030
        Write-Warn (Msg "warn_web_port_busy" @($appPort, $freePort))
        Set-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Value "$freePort"
        $appPort = $freePort
    }

    try {
        [System.IO.File]::WriteAllText($ServerOutLog, "", $Utf8NoBom)
        [System.IO.File]::WriteAllText($ServerErrLog, "", $Utf8NoBom)
    }
    catch {
        $ServerOutLog = Join-Path $StateDir "server.$PID.out.log"
        $ServerErrLog = Join-Path $StateDir "server.$PID.err.log"
    }

    $proc = Start-Process -FilePath $VenvPython `
        -ArgumentList @("manage.py", "runserver", "127.0.0.1:$appPort", "--noreload") `
        -WorkingDirectory $ProjectRoot `
        -WindowStyle Hidden `
        -RedirectStandardOutput $ServerOutLog `
        -RedirectStandardError $ServerErrLog `
        -PassThru

    [System.IO.File]::WriteAllText($PidFile, [string]$proc.Id, $Utf8NoBom)
    [System.IO.File]::WriteAllText($ModeFile, "local", $Utf8NoBom)

    Write-Step (Msg "step_wait_healthy")
    $healthUrl = "http://127.0.0.1:$appPort/health/"
    $timeoutSec = 60
    $elapsed = 0
    while ($elapsed -lt $timeoutSec) {
        if (Test-FlowdowHealthEndpoint -Port $appPort) {
            Write-Host ""
            Write-Ok (Msg "ok_app_healthy" @($healthUrl))
            return $appPort
        }
        if ($proc.HasExited) {
            Write-Host ""
            $errText = ""
            if (Test-Path $ServerErrLog) {
                $errText = [System.IO.File]::ReadAllText($ServerErrLog, [System.Text.Encoding]::UTF8)
            }
            Write-Log "Local server exit $($proc.ExitCode): $errText"
            Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
            throw (Msg "err_local_server_exited" @($proc.ExitCode, $errText.Trim()))
        }
        Start-Sleep -Seconds 1
        $elapsed += 1
        Write-Host "." -NoNewline
    }

    Write-Host ""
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
        & docker compose up -d --build
        if ($LASTEXITCODE -ne 0) {
            throw (Msg "err_docker_compose_up" @($LASTEXITCODE))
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

function Stop-FlowdowServers {
    Write-Step (Msg "step_stop")
    $stoppedAny = $false

    $livePid = Get-LiveLocalServerPid
    if ($null -ne $livePid) {
        Stop-Process -Id $livePid -Force -ErrorAction SilentlyContinue
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
        Write-Ok (Msg "ok_stopped_local" @($livePid))
        $stoppedAny = $true
    }
    elseif (Test-Path $PidFile) {
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    }

    if (Test-DockerDaemon) {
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
                    $stoppedAny = $true
                }
            }
            finally {
                Pop-Location
            }
        }
    }

    if (-not $stoppedAny) {
        Write-Host (Msg "info_nothing_running")
    }
}

try {
    [System.IO.File]::WriteAllText($LogFile, "", $Utf8NoBom)
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host (Msg "banner_title") -ForegroundColor Cyan
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host (Msg "log_location" @($LogFile)) -ForegroundColor DarkGray

    if ($Stop) {
        Stop-FlowdowServers
        if (-not $NoPause -and (-not [Console]::IsInputRedirected)) {
            [void](Read-Host (Msg "prompt_finish"))
        }
        exit 0
    }

    Write-Step (Msg "step_check_folder")
    if ($ProjectRoot.StartsWith($env:TEMP, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw (Msg "err_temp_folder" @($ProjectRoot))
    }
    foreach ($required in @("manage.py", "pyproject.toml", ".env.example")) {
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
        $hasExistingLocal = (($existingDbEngine -like "*sqlite*") -and ((Test-Path (Join-Path $ProjectRoot ".venv")) -or (Test-Path (Join-Path $ProjectRoot "flowdow.sqlite3"))))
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
        $basePython = Ensure-Python312 -SysInfo $sysInfo
        $envPath = Ensure-EnvironmentFile -RuntimeMode "local"
        Sync-EnvVarsFromDotEnv -EnvPath $envPath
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
        Write-Host (Msg "summary_server_log" @($ServerErrLog))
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
