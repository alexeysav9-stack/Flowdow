$script:TrackedEnvKeys = @(
    "PYTHONUTF8", "PYTHONIOENCODING", "DJANGO_SETTINGS_MODULE",
    "DEBUG", "SECRET_KEY", "ALLOWED_HOSTS",
    "DB_ENGINE", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT",
    "MEDIA_ROOT", "STATIC_ROOT", "FLOWDOW_ADMIN_PAYLOAD_B64"
)

function Save-ProcessEnvVars {
    $saved = @{}
    foreach ($key in $script:TrackedEnvKeys) {
        $saved[$key] = [Environment]::GetEnvironmentVariable($key, "Process")
    }
    return $saved
}

function Restore-ProcessEnvVars {
    param([hashtable]$Saved)
    if ($null -eq $Saved) { return }
    foreach ($key in $Saved.Keys) {
        [Environment]::SetEnvironmentVariable($key, $Saved[$key], "Process")
    }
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

function Resolve-FullPathNo83 {
    param([string]$PathValue)
    if ([string]::IsNullOrWhiteSpace($PathValue)) { return "" }
    try {
        if (Test-Path -LiteralPath $PathValue) {
            $fso = New-Object -ComObject Scripting.FileSystemObject
            try {
                if (Test-Path -LiteralPath $PathValue -PathType Container) {
                    return ([string]$fso.GetFolder($PathValue).Path).TrimEnd('\', '/')
                }
                return ([string]$fso.GetFile($PathValue).Path)
            }
            finally {
                [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($fso)
            }
        }
    }
    catch {
    }
    return ([System.IO.Path]::GetFullPath($PathValue)).TrimEnd('\', '/')
}

function Invoke-DownloadWithRetry {
    param(
        [string]$Uri,
        [string]$OutFile,
        [int]$Attempts = 2
    )
    for ($i = 1; $i -le $Attempts; $i++) {
        $wc = $null
        try {
            if (Test-Path $OutFile) {
                Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
            }
            $wc = New-Object System.Net.WebClient
            $wc.Headers.Add("User-Agent", "Mozilla/5.0 (Windows NT; FlowdowSetup)")
            $wc.DownloadFile($Uri, $OutFile)
            return
        }
        catch {
            Write-Log "Download attempt $i failed for ${Uri}: $($_.Exception.Message)"
            if (Test-Path $OutFile) {
                Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
            }
            if ($i -ge $Attempts) { throw }
            Start-Sleep -Seconds 3
        }
        finally {
            if ($null -ne $wc) { $wc.Dispose() }
        }
    }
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

function Invoke-NativeStreaming {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @()
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        & $FilePath @Arguments
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
        return [int]$code
    }
    catch {
        Write-Log "Streaming command failed ($FilePath): $($_.Exception.Message)"
        return 1
    }
    finally {
        $ErrorActionPreference = $prevPref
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

function Test-PortListening {
    param([int]$Port)
    $getNetTcp = Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue
    if ($null -ne $getNetTcp) {
        try {
            $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
            if ($null -ne $listeners) { return $true }
        }
        catch {
        }
    }
    foreach ($addr in @([System.Net.IPAddress]::Loopback, [System.Net.IPAddress]::Any)) {
        $listener = $null
        try {
            $listener = New-Object System.Net.Sockets.TcpListener($addr, $Port)
            $listener.ExclusiveAddressUse = $true
            $listener.Start()
            $listener.Stop()
        }
        catch {
            return $true
        }
        finally {
            if ($null -ne $listener) {
                try { $listener.Stop() } catch {}
            }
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
    $resp = $null
    $reader = $null
    try {
        $req = [System.Net.HttpWebRequest]::Create($healthUrl)
        $req.Method = "GET"
        $req.Proxy = $null
        $req.Timeout = 3000
        $req.ReadWriteTimeout = 3000
        $resp = $req.GetResponse()
        if ([int]$resp.StatusCode -eq 200) {
            $reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), $Utf8NoBom)
            $content = $reader.ReadToEnd()
            if ($content -match '"status"\s*:\s*"healthy"' -and $content -match '"database"') {
                return $true
            }
        }
    }
    catch {
    }
    finally {
        if ($null -ne $reader) { try { $reader.Dispose() } catch {} }
        if ($null -ne $resp) { try { $resp.Close() } catch {} }
    }
    return $false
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

    $allowedRaw = Get-EnvValue -EnvPath $envPath -Key "ALLOWED_HOSTS"
    $hostItems = New-Object System.Collections.Generic.List[string]
    if (-not [string]::IsNullOrWhiteSpace($allowedRaw)) {
        foreach ($h in ($allowedRaw -split ",")) {
            $ht = $h.Trim()
            if (-not [string]::IsNullOrWhiteSpace($ht) -and (-not $hostItems.Contains($ht))) {
                $hostItems.Add($ht)
            }
        }
    }
    if (-not $hostItems.Contains("*")) {
        $changedHosts = $false
        foreach ($reqHost in @("localhost", "127.0.0.1")) {
            if (-not $hostItems.Contains($reqHost)) {
                $hostItems.Add($reqHost)
                $changedHosts = $true
            }
        }
        if ($changedHosts -or [string]::IsNullOrWhiteSpace($allowedRaw)) {
            Set-EnvValue -EnvPath $envPath -Key "ALLOWED_HOSTS" -Value ($hostItems -join ",")
        }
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
