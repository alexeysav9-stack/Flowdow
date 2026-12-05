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
    info_no_admin                 = "Running as a standard Windows user (no administrator rights). Docker install/repair is skipped; Local Mode works fully without admin rights."
    info_local_mode_no_admin      = "Docker is not installed or not ready, and administrator rights are unavailable. Using Local Mode (Python + SQLite) - no admin required."
    info_local_no_admin_summary   = "  Local Mode note:     runs as a normal Windows user; no administrator rights required."
    info_existing_local_mode      = "Existing local configuration (Python + SQLite) detected. Starting in Local Mode (use 'start_windows.bat -Mode docker' to switch to Docker)."
    info_docker_supported         = "System supports Docker Desktop ({0}). Checking Docker availability..."
    info_docker_checking_existing = "Docker is installed. Checking its version, Compose and engine..."
    warn_docker_unsupported       = "Docker Desktop is not supported on this Windows build: {0}"
    warn_switching_to_local       = "Automatically switching to standalone Local Mode (Python + SQLite)."
    warn_docker_failed_fallback   = "Could not start with Docker ({0}). Automatically falling back to Local Mode (Python + SQLite)."
    warn_docker_unavailable_fallback = "Docker is not usable: {0}"
    warn_docker_outdated          = "Docker Desktop {0} is outdated (recommended minimum: {1}). Some Docker features may fail."
    reason_32bit                  = "32-bit Windows OS detected (Docker Desktop requires 64-bit Windows)."
    reason_server                 = "Windows Server edition detected (Docker Desktop requires Windows 10/11 client editions)."
    reason_old_os                 = "Windows version is older than Windows 10 (build {0})."
    reason_old_build              = "Windows 10 build ({0}) is below the minimum required for Docker Desktop / WSL 2 (19044+)."
    reason_no_virt                = "Hardware virtualization (VT-x / AMD-V / SVM) is disabled or unavailable."
    reason_low_disk               = "Insufficient free space on {0} ({1} GB free, at least 4 GB required for Docker)."
    reason_no_admin               = "administrator rights are required to install or repair Docker on this PC."
    reason_docker_not_installed   = "Docker Desktop is not installed on this PC."
    reason_docker_install_failed  = "Docker Desktop installation did not complete."
    reason_docker_outdated        = "the installed Docker Desktop is too old for the Flowdow stack and could not be upgraded automatically."
    reason_docker_no_compose      = "Docker Compose is not available (very old Docker Desktop or Docker Engine without the Compose plugin)."
    reason_docker_not_running     = "the Docker engine did not start (WSL 2 or virtualization may be unavailable)."
    reason_docker_access_denied   = "access to the Docker engine was denied (the current user is not allowed to use Docker)."
    reason_docker_reboot          = "a Windows reboot is required to finish the Docker setup."
    step_docker_check             = "Checking Docker and WSL 2"
    step_docker_install           = "Installing Docker Desktop for Windows"
    step_docker_upgrade           = "Upgrading Docker Desktop for Windows"
    info_wsl_checking             = "Checking WSL 2 subsystem..."
    warn_wsl_configuring          = "WSL 2 is not configured. Trying to install/update WSL..."
    warn_wsl_exit                 = "wsl --install exited with code {0}."
    warn_uac_cancelled            = "Installation was cancelled in UAC or admin rights are unavailable."
    info_winget_docker            = "Trying to install Docker Desktop via winget..."
    info_winget_docker_upgrade    = "Trying to upgrade Docker Desktop via winget..."
    ok_winget_docker              = "Docker Desktop installed via winget."
    ok_winget_docker_upgraded     = "Docker Desktop upgraded via winget."
    warn_winget_docker_fail       = "winget install failed (exit code {0}). Downloading official installer..."
    info_downloading_docker       = "Downloading Docker Desktop ({0}) from {1} ..."
    info_running_docker_installer = "Running Docker Desktop installer (confirm UAC if prompted)..."
    info_running_docker_installer_upgrade = "Running Docker Desktop upgrade (confirm UAC if prompted)..."
    warn_docker_install_needs_admin = "Installing or upgrading Docker Desktop requires administrator rights, which are unavailable."
    warn_docker_compose_missing_try_upgrade = "Docker Compose was not found. Trying to upgrade Docker Desktop to restore it..."
    warn_docker_compose_v1        = "Only legacy Docker Compose v1 is available. Compatibility mode is enabled; upgrading Docker Desktop is recommended."
    warn_docker_restart_attempt   = "Docker Desktop appears to have closed. Trying to start it again..."
    warn_docker_service_disabled  = "Docker Desktop service is disabled or cannot be started without administrator rights."
    warn_docker_windows_containers = "Docker Desktop is in Windows containers mode and could not switch to Linux containers."
    warn_docker_reboot_required   = "Docker Desktop installed, but Windows needs a reboot to activate WSL 2."
    info_reboot_not_needed_for_local = "A reboot is only needed for Docker. Flowdow will start now in Local Mode without a reboot."
    prompt_reboot_or_local        = "Choose: [L] Launch now in Local Mode (Python + SQLite, no reboot) or [Enter] Exit and reboot"
    info_reboot_and_restart       = "Reboot Windows and run start_windows.bat again."
    err_docker_installer_code     = "Docker Desktop installer failed with exit code {0}."
    ok_docker_installed           = "Docker Desktop installed successfully."
    ok_docker_upgraded            = "Docker Desktop has been upgraded."
    warn_docker_upgrade_failed    = "Docker Desktop upgrade did not complete ({0}). Continuing with the installed version."
    err_docker_cli_missing        = "The 'docker' command is still unavailable after installation."
    err_docker_compose_missing    = "Docker Compose v2 is unavailable."
    err_docker_exe_missing        = "Docker Engine is not running and Docker Desktop.exe was not found."
    err_docker_forced_unavailable = "Docker mode was requested, but Docker cannot be used: {0} Run start_windows.bat -Mode local to use Local Mode (Python + SQLite, no admin required)."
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
    warn_docker_compose_up_retry  = "Starting Docker containers failed (exit code {0}). Cleaning up and retrying..."
    warn_docker_compose_up_retry_nobuild = "Retrying without rebuilding images (exit code {0})..."
    warn_docker_health_retry      = "Flowdow did not become healthy ({0}). Restarting containers and retrying..."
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
    warn_username_exists          = "Username '{0}' already exists. Please enter another username."
    warn_pass_validation          = "Password validation failed: {0}"
    err_admin_check               = "Failed to verify existing administrator accounts: {0}"
    err_admin_create              = "Failed to create administrator: {0}"
    step_python_check             = "Checking and preparing Python 3.12+ for Local Mode"
    err_windows_too_old_for_py312 = "Windows version ({0}) is unsupported by Python 3.12+ (Windows 8.1 / Server 2012 R2 or newer required)."
    ok_python_found               = "Found compatible Python {0}: {1}"
    info_python_installing        = "Python 3.12+ with venv support not found. Installing Python 3.12..."
    info_winget_python            = "Trying to install Python 3.12 via winget..."
    warn_winget_python_fail       = "winget Python install failed (exit code {0}). Downloading from python.org..."
    info_downloading_python       = "Downloading Python {0} ({1}) from {2} ..."
    info_running_python_installer = "Installing Python 3.12 silently (15-40 seconds)..."
    warn_python_reboot_note       = "Python installer exited with code 3010 (reboot recommended for system components), continuing because Python 3.12 is already usable."
    err_python_installer_failed   = "Python installer failed with exit code {0}."
    err_python_still_missing      = "Python 3.12+ was not found after installation."
    step_venv_setup               = "Setting up virtual environment (.venv) and dependencies"
    info_venv_creating            = "Creating Python virtual environment (.venv)..."
    warn_venv_recreating          = "Existing .venv is invalid or from another OS. Recreating .venv..."
    warn_venv_recreate_pip        = "Virtual environment .venv has broken pip or packages; recreating .venv cleanly..."
    warn_venv_renamed             = "Could not delete the old .venv; renamed it to {0} and a fresh environment will be created."
    err_venv_locked               = "Could not remove old .venv directory (files may be locked by antivirus or another process)."
    err_venv_create               = "Failed to create .venv: {0}"
    err_ensurepip                 = "Selected Python lacks pip and ensurepip failed: {0}"
    ok_deps_already_installed     = "All Python dependencies are already installed in .venv."
    info_deps_installing          = "Installing Flowdow dependencies..."
    err_deps_install              = "Failed to install Python dependencies (exit code {0}). See {1}."
    ok_deps_installed             = "Python dependencies installed successfully."
    step_local_server_start       = "Starting local Flowdow web server"
    warn_local_server_retry       = "Local server did not start (attempt {0}). Retrying once..."
    warn_local_pg_fallback        = "PostgreSQL connection failed in Local Mode; switching to built-in SQLite database."
    warn_browser_open_failed      = "Could not open the browser automatically. Open {0} manually."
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
    prompt_close                  = "Press Enter to close this window"
    step_stop                     = "Stopping Flowdow server"
    ok_stopped_docker             = "Flowdow Docker containers stopped."
    ok_stopped_local              = "Local Flowdow server stopped (PID {0})."
    info_nothing_running          = "No active Flowdow server was found for this folder."
    err_hints_title               = "Common causes and solutions:"
    err_hint_1                    = "  1. Check internet connectivity for first-time package or image downloads."
    err_hint_2                    = "  2. Check proxy/antivirus access to python.org and pypi.org."
    err_hint_3                    = "  3. Force a mode explicitly: start_windows.bat -Mode local (or -Mode docker)."
    err_hint_4                    = "  4. Full setup log saved to: {0}"
    err_hint_5                    = "  5. No administrator rights? Run start_windows.bat -Mode local (Python + SQLite, no admin needed)."
    prog_downloading              = "Downloading"
    prog_docker_install           = "Installing Docker Desktop"
    prog_docker_start             = "Starting Docker Engine"
    prog_health_wait              = "Waiting for server"
    prog_python_install           = "Installing Python 3.12"
    prog_venv_create              = "Creating .venv"
}

function Load-Messages {
    param(
        [string]$Language,
        [string]$CatalogPath
    )
    $map = @{}
    foreach ($k in $script:FallbackMessages.Keys) {
        $map[$k] = $script:FallbackMessages[$k]
    }
    if ($CatalogPath -and (Test-Path $CatalogPath)) {
        try {
            $raw = [System.IO.File]::ReadAllText($CatalogPath, [System.Text.Encoding]::UTF8)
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
