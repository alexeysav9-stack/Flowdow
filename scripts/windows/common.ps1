$script:TrackedEnvKeys = @(
    "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONUNBUFFERED", "DJANGO_SETTINGS_MODULE",
    "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV",
    "PIP_USER", "PIP_REQUIRE_VIRTUALENV", "PIP_NO_INDEX", "PIP_INDEX_URL",
    "DEBUG", "SECRET_KEY", "ALLOWED_HOSTS",
    "DB_ENGINE", "DB_NAME", "DB_USER", "DB_PASSWORD", "DB_HOST", "DB_PORT",
    "APP_PORT", "HOST_DB_PORT", "COMPOSE_PROJECT_NAME",
    "MEDIA_ROOT", "STATIC_ROOT", "FLOWDOW_ADMIN_PAYLOAD_B64"
)

$script:ConflictingEnvKeys = @(
    "PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV",
    "PIP_USER", "PIP_REQUIRE_VIRTUALENV", "PIP_NO_INDEX"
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

function Clear-ConflictingEnvVars {
    foreach ($key in $script:ConflictingEnvKeys) {
        [Environment]::SetEnvironmentVariable($key, $null, "Process")
    }
}

function Test-IsAdmin {
    try {
        $identity = [System.Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object System.Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([System.Security.Principal.WindowsBuiltInRole]::Administrator)
    }
    catch {
        return $false
    }
}

function Test-CommandExists {
    param([string]$Name)
    if ([string]::IsNullOrWhiteSpace($Name)) { return $false }
    return ($null -ne (Get-Command $Name -ErrorAction SilentlyContinue))
}

function Get-FileVersion {
    param([string]$PathValue)
    if ([string]::IsNullOrWhiteSpace($PathValue)) { return $null }
    try {
        if (-not (Test-Path -LiteralPath $PathValue)) { return $null }
        $info = [System.Diagnostics.FileVersionInfo]::GetVersionInfo($PathValue)
        if ($null -eq $info) { return $null }
        $parsedList = New-Object System.Collections.Generic.List[System.Version]
        foreach ($raw in @($info.FileVersion, $info.ProductVersion)) {
            if ([string]::IsNullOrWhiteSpace($raw)) { continue }
            $parts = @(([string]$raw) -split "[+\s]")
            $clean = ([string]$parts[0]).Trim()
            $parsed = New-Object System.Version(0, 0)
            if ([Version]::TryParse($clean, [ref]$parsed)) {
                $parsedList.Add($parsed)
            }
        }
        if ($parsedList.Count -gt 0) {
            # Prefer real product versions (>= 2.0) over wrapper placeholders like 1.0.0.0 / 0.0.0.0.
            $nonDummy = $parsedList | Where-Object { $_.Major -ge 2 } | Select-Object -First 1
            if ($null -ne $nonDummy) { return $nonDummy }
            return $parsedList[0]
        }
    }
    catch {
    }
    return $null
}

$script:LastProgressLen = 0
$script:LastProgressTick = [DateTime]::MinValue

function Clear-InlineProgress {
    if ($script:LastProgressLen -le 0) { return }
    try {
        if (-not [Console]::IsOutputRedirected) {
            $blank = " " * $script:LastProgressLen
            Write-Host "`r$blank`r" -NoNewline
        }
    }
    catch {
    }
    $script:LastProgressLen = 0
}

function Show-InlineProgress {
    param(
        [string]$Label,
        [int]$Percent = -1,
        [string]$Detail = "",
        [switch]$Force
    )
    try {
        if ([Console]::IsOutputRedirected) { return }
    }
    catch {
        return
    }

    $now = [DateTime]::UtcNow
    if (-not $Force -and (($now - $script:LastProgressTick).TotalMilliseconds -lt 200)) {
        return
    }
    $script:LastProgressTick = $now

    $barWidth = 24
    if ($Percent -ge 0) {
        $clamped = [math]::Max(0, [math]::Min(100, $Percent))
        $filled = [int][math]::Floor(($clamped * $barWidth) / 100)
        $empty = $barWidth - $filled
        $bar = ("#" * $filled) + ("-" * $empty)
        $pctText = "{0,3}%" -f $clamped
        $text = if ($Detail) { "  [$bar] $pctText $Label ($Detail)" } else { "  [$bar] $pctText $Label" }
    }
    else {
        $step = [int]([math]::Floor($now.Ticks / 2500000) % $barWidth)
        $chars = New-Object char[] $barWidth
        for ($i = 0; $i -lt $barWidth; $i++) { $chars[$i] = '-' }
        for ($j = 0; $j -lt 5; $j++) {
            $chars[($step + $j) % $barWidth] = '='
        }
        $bar = -join $chars
        $text = if ($Detail) { "  [$bar] $Label ($Detail)" } else { "  [$bar] $Label" }
    }

    $maxWidth = 79
    try {
        if ([Console]::WindowWidth -gt 20) {
            $maxWidth = [Console]::WindowWidth - 1
        }
    }
    catch {
    }
    if ($text.Length -gt $maxWidth) {
        $text = $text.Substring(0, $maxWidth)
    }

    $padCount = [math]::Max(0, $script:LastProgressLen - $text.Length)
    $padded = $text + (" " * $padCount)
    Write-Host "`r$padded" -NoNewline -ForegroundColor DarkCyan
    $script:LastProgressLen = $text.Length
}

function Complete-InlineProgress {
    param(
        [string]$Label,
        [string]$Detail = ""
    )
    Show-InlineProgress -Label $Label -Percent 100 -Detail $Detail -Force
    try {
        if (-not [Console]::IsOutputRedirected -and $script:LastProgressLen -gt 0) {
            Write-Host ""
        }
    }
    catch {
    }
    $script:LastProgressLen = 0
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
    Clear-InlineProgress
    Write-Log "STEP: $Message"
    Write-Host ""
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Clear-InlineProgress
    Write-Log "OK: $Message"
    Write-Host "[OK] $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Clear-InlineProgress
    Write-Log "WARN: $Message"
    Write-Host "[!] $Message" -ForegroundColor Yellow
}

function Write-Err {
    param([string]$Message)
    Clear-InlineProgress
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

function Format-Megabytes {
    param([long]$Bytes)
    return [string]::Format([System.Globalization.CultureInfo]::InvariantCulture, "{0:0.0}", ($Bytes / 1MB))
}

function Invoke-DownloadWithRetry {
    param(
        [string]$Uri,
        [string]$OutFile,
        [string]$Label = "Downloading",
        [int]$Attempts = 3
    )
    for ($i = 1; $i -le $Attempts; $i++) {
        $resp = $null
        $inStream = $null
        $outStream = $null
        try {
            if (Test-Path $OutFile) {
                Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
            }
            $req = [System.Net.HttpWebRequest]::Create($Uri)
            $req.Method = "GET"
            $req.UserAgent = "Mozilla/5.0 (Windows NT; FlowdowSetup)"
            $req.AllowAutoRedirect = $true
            $req.MaximumAutomaticRedirections = 10
            $req.Timeout = 30000
            $req.ReadWriteTimeout = 60000
            if ($null -ne $req.Proxy) {
                try {
                    $req.Proxy.Credentials = [System.Net.CredentialCache]::DefaultNetworkCredentials
                }
                catch {
                }
            }

            $resp = $req.GetResponse()
            $totalBytes = [long]$resp.ContentLength
            $inStream = $resp.GetResponseStream()
            $outStream = [System.IO.File]::Create($OutFile)

            $buffer = New-Object byte[] 65536
            [long]$received = 0
            while ($true) {
                $read = $inStream.Read($buffer, 0, $buffer.Length)
                if ($read -le 0) { break }
                $outStream.Write($buffer, 0, $read)
                $received += $read
                $dlMb = Format-Megabytes -Bytes $received
                if ($totalBytes -gt 0) {
                    $pct = [int][math]::Floor(($received * 100) / $totalBytes)
                    $totMb = Format-Megabytes -Bytes $totalBytes
                    Show-InlineProgress -Label $Label -Percent $pct -Detail "$dlMb / $totMb MB"
                }
                else {
                    Show-InlineProgress -Label $Label -Detail "$dlMb MB"
                }
            }
            $outStream.Flush()
            $outStream.Dispose()
            $outStream = $null

            if (-not (Test-Path -LiteralPath $OutFile) -or ((Get-Item -LiteralPath $OutFile).Length -le 0)) {
                throw "Downloaded file is empty: $OutFile"
            }

            $finalMb = Format-Megabytes -Bytes $received
            if ($totalBytes -gt 0) {
                $totMb = Format-Megabytes -Bytes $totalBytes
                Complete-InlineProgress -Label $Label -Detail "$finalMb / $totMb MB"
            }
            else {
                Complete-InlineProgress -Label $Label -Detail "$finalMb MB"
            }
            return
        }
        catch {
            Clear-InlineProgress
            Write-Log "Download attempt $i failed for ${Uri}: $($_.Exception.Message)"
            if (Test-Path $OutFile) {
                Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
            }
            if ($i -ge $Attempts) {
                if (Test-CommandExists "curl.exe") {
                    Write-Log "Trying curl.exe fallback download for $Uri"
                    $curlRes = Invoke-ProcessWithProgress -FilePath "curl.exe" -Arguments @(
                        "-fL", "--retry", "2", "--connect-timeout", "20", "-o", $OutFile, $Uri
                    ) -Label $Label -TimeoutSec 300 -CaptureOutput
                    if ($curlRes.ExitCode -eq 0 -and (Test-Path -LiteralPath $OutFile) -and ((Get-Item -LiteralPath $OutFile).Length -gt 0)) {
                        return
                    }
                    Write-Log "curl.exe fallback failed (exit=$($curlRes.ExitCode)): $($curlRes.Output)"
                    if (Test-Path $OutFile) {
                        Remove-Item -Path $OutFile -Force -ErrorAction SilentlyContinue
                    }
                }
                throw
            }
            Start-Sleep -Seconds 3
        }
        finally {
            if ($null -ne $outStream) { try { $outStream.Dispose() } catch {} }
            if ($null -ne $inStream) { try { $inStream.Dispose() } catch {} }
            if ($null -ne $resp) { try { $resp.Close() } catch {} }
        }
    }
}

function Format-WindowsCommandLineArgs {
    param([string[]]$Arguments = @())
    if ($null -eq $Arguments -or $Arguments.Count -eq 0) { return "" }
    $formatted = New-Object System.Collections.Generic.List[string]
    foreach ($arg in $Arguments) {
        if ($null -eq $arg -or $arg.Length -eq 0) {
            $formatted.Add('""')
            continue
        }
        if ($arg -notmatch '[\s"]') {
            $formatted.Add($arg)
            continue
        }
        $escaped = [regex]::Replace($arg, '(\\*)"', '$1$1\"')
        $escaped = [regex]::Replace($escaped, '(\\+)$', '$1$1')
        $formatted.Add('"' + $escaped + '"')
    }
    return ($formatted -join " ")
}

function Invoke-ProcessWithProgress {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @(),
        [string]$Label,
        [int]$TimeoutSec = 0,
        [switch]$RunAs,
        [switch]$CaptureOutput
    )
    $outTmp = $null
    $errTmp = $null
    $spArgs = @{
        FilePath = $FilePath
        PassThru = $true
    }
    $formattedArgs = Format-WindowsCommandLineArgs -Arguments $Arguments
    if (-not [string]::IsNullOrWhiteSpace($formattedArgs)) {
        $spArgs["ArgumentList"] = $formattedArgs
    }
    if ($RunAs) {
        $spArgs["Verb"] = "RunAs"
        $spArgs["Wait"] = $true
    }
    elseif ($CaptureOutput) {
        $stamp = [Guid]::NewGuid().ToString("N").Substring(0, 8)
        $outTmp = Join-Path $env:TEMP "flowdow_proc_${stamp}.out.log"
        $errTmp = Join-Path $env:TEMP "flowdow_proc_${stamp}.err.log"
        $spArgs["WindowStyle"] = "Hidden"
        $spArgs["RedirectStandardOutput"] = $outTmp
        $spArgs["RedirectStandardError"] = $errTmp
    }

    try {
        $startedAt = [DateTime]::UtcNow
        if ($RunAs) {
            Show-InlineProgress -Label $Label -Detail "UAC" -Force
        }
        $proc = $null
        try {
            $proc = Start-Process @spArgs
        }
        catch {
            Clear-InlineProgress
            Write-Log "Start-Process failed for $FilePath (runAs=$RunAs): $($_.Exception.Message)"
            if ($RunAs) { throw }
            return [PSCustomObject]@{ ExitCode = 1; Output = $_.Exception.Message }
        }
        $monitoringLost = $false
        $timedOut = $false
        while (-not $RunAs -and $null -ne $proc) {
            $hasExited = $true
            try {
                $hasExited = $proc.HasExited
            }
            catch {
                $monitoringLost = $true
                break
            }
            if ($hasExited) { break }
            $sec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
            if ($TimeoutSec -gt 0 -and $sec -ge $TimeoutSec) {
                $timedOut = $true
                try {
                    Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
                }
                catch {
                }
                break
            }
            Show-InlineProgress -Label $Label -Detail "${sec}s"
            Start-Sleep -Milliseconds 250
        }
        $exitCode = 0
        if ($timedOut) {
            $exitCode = 124
        }
        elseif ($null -ne $proc) {
            try {
                if (-not $RunAs -and (-not $monitoringLost)) { $proc.WaitForExit() }
                if ($null -ne $proc.ExitCode) { $exitCode = [int]$proc.ExitCode }
            }
            catch {
                Write-Log "Could not read exit code for $FilePath (runAs=$RunAs): $($_.Exception.Message)"
                $exitCode = 0
            }
        }
        $totalSec = [int][math]::Floor(([DateTime]::UtcNow - $startedAt).TotalSeconds)
        if ($exitCode -eq 0) {
            Complete-InlineProgress -Label $Label -Detail "${totalSec}s"
        }
        else {
            Clear-InlineProgress
        }

        $captured = ""
        if ($CaptureOutput) {
            $parts = @()
            if ($outTmp -and (Test-Path $outTmp)) {
                $parts += ([System.IO.File]::ReadAllText($outTmp, [System.Text.Encoding]::UTF8)).Trim()
            }
            if ($errTmp -and (Test-Path $errTmp)) {
                $parts += ([System.IO.File]::ReadAllText($errTmp, [System.Text.Encoding]::UTF8)).Trim()
            }
            $captured = (($parts | Where-Object { $_ }) -join "`n").Trim()
        }
        if ($timedOut) {
            $timeoutMsg = "Process timed out after $TimeoutSec seconds."
            $captured = if ($captured) { "$captured`n$timeoutMsg" } else { $timeoutMsg }
        }
        return [PSCustomObject]@{
            ExitCode = $exitCode
            Output   = $captured
        }
    }
    finally {
        if ($outTmp -and (Test-Path $outTmp)) { Remove-Item -Path $outTmp -Force -ErrorAction SilentlyContinue }
        if ($errTmp -and (Test-Path $errTmp)) { Remove-Item -Path $errTmp -Force -ErrorAction SilentlyContinue }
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
    $addrs = New-Object System.Collections.Generic.List[System.Net.IPAddress]
    $addrs.Add([System.Net.IPAddress]::Loopback)
    $addrs.Add([System.Net.IPAddress]::Any)
    if ([System.Net.Sockets.Socket]::OSSupportsIPv6) {
        $addrs.Add([System.Net.IPAddress]::IPv6Loopback)
    }
    foreach ($addr in $addrs) {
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
    for ($idx = 0; $idx -lt $lines.Count; $idx++) {
        $line = ([string]$lines[$idx]).TrimStart([char]0xFEFF)
        if ($line -match "^\s*#") { continue }
        if ($line -match "^\s*$([regex]::Escape($Key))\s*=\s*(.*)$") {
            return $matches[1].Trim().Trim('"').Trim("'")
        }
    }
    return $Default
}

function Get-EnvIntValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [int]$Default
    )
    $raw = Get-EnvValue -EnvPath $EnvPath -Key $Key -Default ""
    $parsed = 0
    if ([int]::TryParse($raw, [ref]$parsed) -and $parsed -ge 1 -and $parsed -le 65535) {
        return $parsed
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
    for ($idx = 0; $idx -lt $lines.Count; $idx++) {
        $line = ([string]$lines[$idx]).TrimStart([char]0xFEFF)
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
        $raw = ([System.IO.File]::ReadAllText($examplePath, [System.Text.Encoding]::UTF8)).TrimStart([char]0xFEFF)
        [System.IO.File]::WriteAllText($envPath, $raw.Replace("`r`n", "`n"), $Utf8NoBom)
        Write-Ok (Msg "ok_env_created")
    }
    else {
        $raw = [System.IO.File]::ReadAllText($envPath, [System.Text.Encoding]::UTF8)
        $cleanRaw = $raw.TrimStart([char]0xFEFF).Replace("`r`n", "`n")
        if ($cleanRaw -ne $raw) {
            [System.IO.File]::WriteAllText($envPath, $cleanRaw, $Utf8NoBom)
        }
        Write-Ok (Msg "ok_env_found")
    }

    $dbEngine = Get-EnvValue -EnvPath $envPath -Key "DB_ENGINE"
    $dbPassword = Get-EnvValue -EnvPath $envPath -Key "DB_PASSWORD"
    $insecureDbPasswords = @("", "flowdow_secure_password", "flowdow", "postgres", "password", "changeme", "admin")

    if ($RuntimeMode -eq "docker") {
        if ([string]::IsNullOrWhiteSpace($dbEngine) -or ($dbEngine -like "*sqlite*")) {
            Set-EnvValue -EnvPath $envPath -Key "DB_ENGINE" -Value "django.db.backends.postgresql"
            Write-Ok (Msg "ok_env_postgres")
        }
        $debugVal = (Get-EnvValue -EnvPath $envPath -Key "DEBUG").ToLowerInvariant()
        if (($debugVal -notin @("true", "1", "yes", "on")) -and ($insecureDbPasswords -contains $dbPassword)) {
            Set-EnvValue -EnvPath $envPath -Key "DEBUG" -Value "True"
            Write-Ok (Msg "ok_env_debug_local")
        }
    }
    else {
        $dbHost = Get-EnvValue -EnvPath $envPath -Key "DB_HOST" -Default "localhost"
        $dbUser = Get-EnvValue -EnvPath $envPath -Key "DB_USER" -Default "flowdow"
        $dbPort = Get-EnvIntValue -EnvPath $envPath -Key "DB_PORT" -Default 5432
        $isDefaultPgConfig = (($dbHost -in @("", "localhost", "127.0.0.1", "db")) -and ($dbUser -in @("", "flowdow")) -and ($insecureDbPasswords -contains $dbPassword))
        $customPgReachable = ((-not $isDefaultPgConfig) -and ($dbHost -ne "db") -and (Test-PortListening -Port $dbPort))

        if ([string]::IsNullOrWhiteSpace($dbEngine) -or (($dbEngine -like "*postgresql*") -and (-not $customPgReachable))) {
            Set-EnvValue -EnvPath $envPath -Key "DB_ENGINE" -Value "django.db.backends.sqlite3"
            if ($dbHost -eq "db") {
                Set-EnvValue -EnvPath $envPath -Key "DB_HOST" -Value "localhost"
            }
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
