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

function Stop-LocalServer {
    $livePid = Get-LiveLocalServerPid
    if ($null -ne $livePid) {
        Stop-Process -Id $livePid -Force -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 500
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
        Write-Ok (Msg "ok_stopped_local" @($livePid))
        return $true
    }
    if (Test-Path $PidFile) {
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue
    }
    return $false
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

    $probeCode = "import sys, venv, ensurepip, ssl, sqlite3; assert sys.prefix == sys.base_prefix; print('{0}.{1}.{2}|{3}'.format(sys.version_info[0], sys.version_info[1], sys.version_info[2], sys.executable))"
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
        $venvPrefix = (Join-Path $ProjectRoot ".venv").TrimEnd('\', '/')
        if ($realExe -like "*\Microsoft\WindowsApps\*") { return $null }
        if ($realExe.StartsWith($venvPrefix, [System.StringComparison]::OrdinalIgnoreCase)) { return $null }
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
        $wgCode = Invoke-NativeStreaming -FilePath "winget" -Arguments @(
            "install", "--id", "Python.Python.3.12", "-e", "--scope", "user",
            "--accept-package-agreements", "--accept-source-agreements", "--silent"
        )
        Write-Log "winget python exit=$wgCode"
        Refresh-SessionPath
        $found = Find-Python312
        if ($null -ne $found) {
            Write-Ok (Msg "ok_python_found" @($found.Version, $found.Executable))
            return $found.Executable
        }
        if ($wgCode -ne 0) {
            Write-Warn (Msg "warn_winget_python_fail" @($wgCode))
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
    Invoke-DownloadWithRetry -Uri $downloadUrl -OutFile $installerPath -Label (Msg "prog_downloading")

    Write-Host (Msg "info_running_python_installer")
    $procRes = Invoke-ProcessWithProgress -FilePath $installerPath -Arguments @(
        "/quiet", "InstallAllUsers=0", "PrependPath=1", "Include_pip=1", "Include_launcher=0", "Include_test=0"
    ) -Label (Msg "prog_python_install")

    if ($procRes.ExitCode -notin @(0, 3010)) {
        throw (Msg "err_python_installer_failed" @($procRes.ExitCode))
    }

    Refresh-SessionPath
    $found = Find-Python312
    if ($null -eq $found) {
        throw (Msg "err_python_still_missing")
    }
    if ($procRes.ExitCode -eq 3010) {
        Write-Warn (Msg "warn_python_reboot_note")
    }

    Write-Ok (Msg "ok_python_found" @($found.Version, $found.Executable))
    return $found.Executable
}

function Remove-BrokenVenv {
    param([string]$VenvDir)
    if (-not (Test-Path $VenvDir)) { return }
    [void](Stop-LocalServer)
    try {
        Remove-Item -Path $VenvDir -Recurse -Force -ErrorAction Stop
    }
    catch {
        Start-Sleep -Seconds 1
        try {
            Remove-Item -Path $VenvDir -Recurse -Force -ErrorAction Stop
        }
        catch {
            $leaf = Split-Path $VenvDir -Leaf
            $backupLeaf = $leaf + ".broken." + (Get-Date -Format "yyyyMMddHHmmss")
            try {
                Rename-Item -LiteralPath $VenvDir -NewName $backupLeaf -ErrorAction Stop
            }
            catch {
                throw (Msg "err_venv_locked")
            }
            Write-Warn (Msg "warn_venv_renamed" @($backupLeaf))
        }
    }
    if (Test-Path $VenvDir) {
        throw (Msg "err_venv_locked")
    }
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
            Remove-BrokenVenv -VenvDir $venvDir
        }
        else {
            Write-Host (Msg "info_venv_creating")
        }
    }
    else {
        $venvProbe = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-c", "import sys; assert sys.version_info >= (3, 12)")
        if ($venvProbe.ExitCode -ne 0) {
            Write-Warn (Msg "warn_venv_recreating")
            Remove-BrokenVenv -VenvDir $venvDir
            $needCreateVenv = $true
        }
    }

    if ($needCreateVenv) {
        $mkRes = Invoke-ProcessWithProgress -FilePath $BasePython -Arguments @("-m", "venv", $venvDir) -Label (Msg "prog_venv_create") -CaptureOutput
        if ($mkRes.ExitCode -ne 0 -or (-not (Test-Path $venvPython))) {
            throw (Msg "err_venv_create" @($mkRes.Output))
        }
    }

    $pipCheck = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-m", "pip", "--version")
    if ($pipCheck.ExitCode -ne 0) {
        $epRes = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-m", "ensurepip", "--upgrade")
        $pipRecheck = Invoke-NativeQuiet -FilePath $venvPython -Arguments @("-m", "pip", "--version")
        if ($epRes.ExitCode -ne 0 -or $pipRecheck.ExitCode -ne 0) {
            $epErr = if ($epRes.Output) { $epRes.Output } else { $pipRecheck.Output }
            throw (Msg "err_ensurepip" @($epErr))
        }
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

    $pipArgs = @("-m", "pip", "install", "--prefer-binary", "--disable-pip-version-check", "--no-input", "--retries", "5", "--timeout", "60")
    $wheelhouse = Join-Path $ProjectRoot "wheelhouse"
    if (Test-Path $wheelhouse) {
        $pipArgs += @("--find-links", $wheelhouse)
    }
    $pipArgs += $packages

    $pipCode = 1
    for ($attempt = 1; $attempt -le 3; $attempt++) {
        $currentArgs = @()
        $currentArgs += $pipArgs
        if ($attempt -gt 1) {
            $currentArgs += @("--no-cache-dir")
        }
        $pipCode = Invoke-NativeStreaming -FilePath $venvPython -Arguments $currentArgs
        if ($pipCode -eq 0) { break }
        Write-Log "pip install attempt $attempt exited with code $pipCode"
        if ($attempt -lt 3) { Start-Sleep -Seconds 3 }
    }
    Write-Log "pip install exited with code $pipCode"

    if ($pipCode -ne 0) {
        throw (Msg "err_deps_install" @($pipCode, $LogFile))
    }

    Write-Ok (Msg "ok_deps_installed")
    return $venvPython
}

function Ensure-AdminAccount {
    param(
        [ValidateSet("docker", "local")]
        [string]$RuntimeMode,
        [string]$PythonExe = ""
    )

    Write-Step (Msg "step_admin_check")
    $bootstrapLocal = Join-Path $ProjectRoot "scripts\admin_bootstrap.py"

    if ($RuntimeMode -eq "docker") {
        $checkRes = Invoke-ComposeQuiet -Arguments @("exec", "-T", "web", "python", "scripts/admin_bootstrap.py", "--check")
    }
    else {
        $checkRes = Invoke-NativeQuiet -FilePath $PythonExe -Arguments @($bootstrapLocal, "--check")
    }

    if ($checkRes.ExitCode -ne 0) {
        throw (Msg "err_admin_check" @($checkRes.Output))
    }
    if ($checkRes.Output -match "YES") {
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

    $username = Read-Host (Msg "prompt_admin_user")
    if ([string]::IsNullOrWhiteSpace($username)) { $username = "admin" }

    $email = Read-Host (Msg "prompt_admin_email")
    if ([string]::IsNullOrWhiteSpace($email)) { $email = "admin@flowdow.local" }

    while ($true) {
        try {
            $sec1 = Read-Host (Msg "prompt_admin_pass1") -AsSecureString
            $sec2 = Read-Host (Msg "prompt_admin_pass2") -AsSecureString
            $bstr1 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec1)
            $bstr2 = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec2)
            try {
                $pass1 = [Runtime.InteropServices.Marshal]::PtrToStringUni($bstr1)
                $pass2 = [Runtime.InteropServices.Marshal]::PtrToStringUni($bstr2)
            }
            finally {
                [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr1)
                [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr2)
            }
        }
        catch {
            $pass1 = Read-Host (Msg "prompt_admin_pass1")
            $pass2 = Read-Host (Msg "prompt_admin_pass2")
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
        $b64Payload = [Convert]::ToBase64String($Utf8NoBom.GetBytes($jsonPayload))

        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $prevEnvPayload = $env:FLOWDOW_ADMIN_PAYLOAD_B64
        try {
            if ($RuntimeMode -eq "docker") {
                $createRes = Invoke-ComposeQuiet -Arguments @(
                    "exec", "-T", "-e", "FLOWDOW_ADMIN_PAYLOAD_B64=$b64Payload",
                    "web", "python", "scripts/admin_bootstrap.py", "--create"
                )
                $resOut = [string]$createRes.Output
                $resCode = [int]$createRes.ExitCode
            }
            else {
                $env:FLOWDOW_ADMIN_PAYLOAD_B64 = $b64Payload
                $resOut = (& $PythonExe $bootstrapLocal --create 2>&1) | Out-String
                $resCode = $LASTEXITCODE
                if ($null -eq $resCode) { $resCode = 0 }
            }
        }
        finally {
            if ($null -eq $prevEnvPayload) {
                Remove-Item Env:FLOWDOW_ADMIN_PAYLOAD_B64 -ErrorAction SilentlyContinue
            }
            else {
                $env:FLOWDOW_ADMIN_PAYLOAD_B64 = $prevEnvPayload
            }
            $ErrorActionPreference = $prevPref
        }

        if ($resCode -eq 0 -and $resOut -match "CREATED_OK") {
            Write-Ok (Msg "ok_admin_created" @($username.Trim()))
            break
        }
        elseif ($resOut -match "USERNAME_EXISTS") {
            Write-Warn (Msg "warn_username_exists" @($username.Trim()))
            $username = Read-Host (Msg "prompt_admin_user")
            if ([string]::IsNullOrWhiteSpace($username)) { $username = "admin" }
        }
        elseif ($resOut -match "VALIDATION_ERROR:([^\r\n]+)") {
            Write-Warn (Msg "warn_pass_validation" @($matches[1].Trim()))
        }
        else {
            throw (Msg "err_admin_create" @($resOut.Trim()))
        }
    }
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

    $appPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Default "8000"
    $appPort = 8000
    [void][int]::TryParse($appPortRaw, [ref]$appPort)

    $existingPid = Get-LiveLocalServerPid
    if ($null -ne $existingPid -and (Test-FlowdowHealthEndpoint -Port $appPort)) {
        $migCheck = Invoke-NativeQuiet -FilePath $VenvPython -Arguments @("manage.py", "migrate", "--check", "--noinput")
        if ($migCheck.ExitCode -eq 0) {
            Ensure-AdminAccount -RuntimeMode "local" -PythonExe $VenvPython
            Write-Ok (Msg "ok_already_running" @("http://127.0.0.1:$appPort"))
            return $appPort
        }
    }

    [void](Stop-LocalServer)

    Write-Step (Msg "step_migrations")
    $migRes = Invoke-NativeQuiet -FilePath $VenvPython -Arguments @("manage.py", "migrate", "--noinput")
    Write-Log $migRes.Output
    if ($migRes.ExitCode -ne 0) {
        throw (Msg "err_migrations" @($migRes.Output))
    }
    Write-Ok (Msg "ok_migrations")

    Ensure-AdminAccount -RuntimeMode "local" -PythonExe $VenvPython

    Write-Step (Msg "step_local_server_start")
    if (Test-PortListening -Port $appPort) {
        $freePort = Find-FreePort -StartPort 8001 -EndPort 8030
        Write-Warn (Msg "warn_web_port_busy" @($appPort, $freePort))
        Set-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Value "$freePort"
        $appPort = $freePort
    }

    $env:PYTHONUNBUFFERED = "1"
    $healthUrl = "http://127.0.0.1:$appPort/health/"
    $timeoutSec = 120
    $maxAttempts = 2
    $lastError = "Local server did not start."

    for ($attempt = 1; $attempt -le $maxAttempts; $attempt++) {
        if ($attempt -gt 1) {
            Write-Warn (Msg "warn_local_server_retry" @($attempt - 1))
            Start-Sleep -Seconds 2
            if (Test-PortListening -Port $appPort) {
                $freePort = Find-FreePort -StartPort 8001 -EndPort 8030
                Write-Warn (Msg "warn_web_port_busy" @($appPort, $freePort))
                Set-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Value "$freePort"
                $appPort = $freePort
                $healthUrl = "http://127.0.0.1:$appPort/health/"
            }
        }

        try {
            [System.IO.File]::WriteAllText($script:ServerOutLog, "", $Utf8NoBom)
            [System.IO.File]::WriteAllText($script:ServerErrLog, "", $Utf8NoBom)
        }
        catch {
            $script:ServerOutLog = Join-Path $StateDir "server.$PID.out.log"
            $script:ServerErrLog = Join-Path $StateDir "server.$PID.err.log"
        }

        $proc = Start-Process -FilePath $VenvPython `
            -ArgumentList @("manage.py", "runserver", "127.0.0.1:$appPort", "--noreload") `
            -WorkingDirectory $ProjectRoot `
            -WindowStyle Hidden `
            -RedirectStandardOutput $script:ServerOutLog `
            -RedirectStandardError $script:ServerErrLog `
            -PassThru

        [System.IO.File]::WriteAllText($PidFile, [string]$proc.Id, $Utf8NoBom)
        [System.IO.File]::WriteAllText($ModeFile, "local", $Utf8NoBom)

        Write-Step (Msg "step_wait_healthy")
        $startedAt = [DateTime]::UtcNow
        $deadline = $startedAt.AddSeconds($timeoutSec)
        $exitedEarly = $false

        while ([DateTime]::UtcNow -lt $deadline) {
            if (Test-FlowdowHealthEndpoint -Port $appPort) {
                $doneSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
                Complete-InlineProgress -Label (Msg "prog_health_wait") -Detail "${doneSec}s"
                Write-Ok (Msg "ok_app_healthy" @($healthUrl))
                return $appPort
            }
            $hasExited = $false
            try {
                $hasExited = $proc.HasExited
            }
            catch {
            }
            if ($hasExited) {
                Clear-InlineProgress
                $errText = ""
                if (Test-Path $script:ServerErrLog) {
                    $errText = [System.IO.File]::ReadAllText($script:ServerErrLog, [System.Text.Encoding]::UTF8)
                }
                $exitCode = 0
                try { $exitCode = [int]$proc.ExitCode } catch {}
                Write-Log "Local server exit ${exitCode}: $errText"
                $lastError = Msg "err_local_server_exited" @($exitCode, $errText.Trim())
                $exitedEarly = $true
                break
            }
            $elapsedSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
            $pct = [int][math]::Min(99, [math]::Floor(($elapsedSec * 100) / $timeoutSec))
            Show-InlineProgress -Label (Msg "prog_health_wait") -Percent $pct -Detail "${elapsedSec}s / ${timeoutSec}s"
            Start-Sleep -Milliseconds 500
        }

        Clear-InlineProgress
        try {
            $stillRunning = $false
            try { $stillRunning = (-not $proc.HasExited) } catch {}
            if ($stillRunning) {
                Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
            }
        }
        catch {
        }
        Remove-Item -Path $PidFile -Force -ErrorAction SilentlyContinue

        if (-not $exitedEarly) {
            if (Test-Path $script:ServerErrLog) {
                $errTail = [System.IO.File]::ReadAllText($script:ServerErrLog, [System.Text.Encoding]::UTF8)
                Write-Log "Local server timeout stderr: $errTail"
            }
            $lastError = Msg "err_app_timeout" @($healthUrl, $timeoutSec)
        }
    }

    throw $lastError
}
