param(
    [switch]$NoBrowser,
    [switch]$NoPause,
    [switch]$SkipAdminPrompt
)

$ErrorActionPreference = "Stop"

[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LogFile = Join-Path $env:TEMP "flowdow_windows_setup.log"

function Write-Log {
    param([string]$Message)
    $ts = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
    Add-Content -Path $LogFile -Value "[$ts] $Message" -Encoding UTF8
}

function Write-Step {
    param([string]$Message)
    Write-Log "STEP: $Message"
    Write-Host "`n==> $Message" -ForegroundColor Cyan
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
        [string[]]$Arguments
    )
    $prevPref = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
        return [PSCustomObject]@{
            ExitCode = $code
            Output   = ($output | Out-String).Trim()
        }
    }
    finally {
        $ErrorActionPreference = $prevPref
    }
}

function Refresh-SessionPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    if ($machinePath) { $parts += $machinePath }
    if ($userPath) { $parts += $userPath }
    $dockerBin = Join-Path $env:ProgramFiles "Docker\Docker\resources\bin"
    if (Test-Path $dockerBin) { $parts += $dockerBin }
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
    $res = Invoke-NativeQuiet -FilePath "docker" -Arguments @("info", "--format", "{{.ServerVersion}}")
    return ($res.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($res.Output))
}

function Test-PortListening {
    param([int]$Port)
    $getNetTcp = Get-Command Get-NetTCPConnection -ErrorAction SilentlyContinue
    if ($null -ne $getNetTcp) {
        $listeners = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        if ($null -ne $listeners) { return $true }
        return $false
    }
    try {
        $listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, $Port)
        $listener.Start()
        $listener.Stop()
        return $false
    }
    catch {
        return $true
    }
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
    throw "Не удалось найти свободный порт в диапазоне $StartPort..$EndPort."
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
    $token = [Convert]::ToBase64String($bytes).Replace("+", "-").Replace("/", "_").TrimEnd("=")
    return $token
}

function Get-EnvValue {
    param(
        [string]$EnvPath,
        [string]$Key,
        [string]$Default = ""
    )
    if (-not (Test-Path $EnvPath)) { return $Default }
    foreach ($line in (Get-Content -Path $EnvPath -Encoding UTF8)) {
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
        $lines = @(Get-Content -Path $EnvPath -Encoding UTF8)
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
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($EnvPath, (($newLines -join "`n") + "`n"), $utf8NoBom)
}

function Ensure-EnvironmentFile {
    $envPath = Join-Path $ProjectRoot ".env"
    $examplePath = Join-Path $ProjectRoot ".env.example"

    if (-not (Test-Path $envPath)) {
        if (-not (Test-Path $examplePath)) {
            throw "Не найден файл .env.example в папке $ProjectRoot."
        }
        $raw = [System.IO.File]::ReadAllText($examplePath, [System.Text.Encoding]::UTF8)
        $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
        [System.IO.File]::WriteAllText($envPath, $raw.Replace("`r`n", "`n"), $utf8NoBom)
        Write-Ok "Создан файл .env из .env.example."
    }
    else {
        $raw = [System.IO.File]::ReadAllText($envPath, [System.Text.Encoding]::UTF8)
        if ($raw.Contains("`r`n")) {
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($envPath, $raw.Replace("`r`n", "`n"), $utf8NoBom)
        }
        Write-Ok "Файл .env найден."
    }

    $dbEngine = Get-EnvValue -EnvPath $envPath -Key "DB_ENGINE"
    if ([string]::IsNullOrWhiteSpace($dbEngine) -or ($dbEngine -like "*sqlite*")) {
        Set-EnvValue -EnvPath $envPath -Key "DB_ENGINE" -Value "django.db.backends.postgresql"
        Write-Ok "Настроен DB_ENGINE=django.db.backends.postgresql для полноценного Docker-стека."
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
        Write-Ok "Сгенерирован надёжный SECRET_KEY в .env."
    }

    return $envPath
}

function Install-DockerDesktop {
    Write-Step "Установка Docker Desktop для Windows"

    $cpu = Get-CimInstance -ClassName Win32_Processor -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -ne $cpu -and $cpu.VirtualizationFirmwareEnabled -eq $false) {
        throw "Аппаратная виртуализация (VT-x / AMD-V) отключена в BIOS/UEFI. Включите виртуализацию в BIOS и повторите запуск start_windows.bat."
    }

    $wslCmd = Get-Command wsl.exe -ErrorAction SilentlyContinue
    if ($null -ne $wslCmd) {
        Write-Host "Проверяем подсистему WSL 2..."
        $wslCheck = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
        if ($wslCheck.ExitCode -ne 0) {
            Write-Warn "WSL 2 не настроен. Пробуем установить/обновить компонент WSL..."
            $wslProc = Start-Process -FilePath "wsl.exe" -ArgumentList "--install", "--no-distribution" -Verb RunAs -Wait -PassThru
            if ($wslProc.ExitCode -ne 0 -and $wslProc.ExitCode -ne 3010) {
                Write-Warn "Команда wsl --install завершилась с кодом $($wslProc.ExitCode). Продолжаем установку Docker Desktop..."
            }
        }
    }

    $installed = $false
    $winget = Get-Command winget -ErrorAction SilentlyContinue
    if ($null -ne $winget) {
        Write-Host "Пробуем установить Docker Desktop через winget (это может занять несколько минут)..."
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            & winget install --id Docker.DockerDesktop -e --accept-package-agreements --accept-source-agreements --disable-interactivity
            $wgCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $prevPref
        }
        Write-Log "winget exit=$wgCode"
        if ($wgCode -eq 0) {
            $installed = $true
            Write-Ok "Docker Desktop установлен через winget."
        }
        else {
            Write-Warn "Установить через winget не удалось (код $wgCode). Скачиваем официальный установщик..."
        }
    }

    if (-not $installed) {
        $arch = if ($env:PROCESSOR_ARCHITECTURE -eq "ARM64") { "arm64" } else { "amd64" }
        $downloadUrl = "https://desktop.docker.com/win/main/$arch/Docker%20Desktop%20Installer.exe"
        $installerPath = Join-Path $env:TEMP "DockerDesktopInstaller.exe"

        Write-Host "Скачиваем Docker Desktop ($arch) с $downloadUrl ..."
        [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -Uri $downloadUrl -OutFile $installerPath -UseBasicParsing

        Write-Host "Запускаем установщик Docker Desktop (подтвердите окно контроля учётных записей UAC)..."
        $proc = Start-Process -FilePath $installerPath -ArgumentList "install", "--accept-license" -Verb RunAs -Wait -PassThru
        if ($proc.ExitCode -eq 3010) {
            Write-Warn "Docker Desktop установлен, но требуется перезагрузка Windows для активации WSL 2."
            Write-Host "Перезагрузите компьютер и снова запустите start_windows.bat." -ForegroundColor Yellow
            exit 0
        }
        if ($proc.ExitCode -ne 0) {
            throw "Установщик Docker Desktop завершился с ошибкой (код $($proc.ExitCode)). Подробности в логе: $LogFile"
        }
        Write-Ok "Docker Desktop успешно установлен."
    }

    Refresh-SessionPath
}

function Ensure-DockerReady {
    Write-Step "Проверка Docker и WSL 2"
    Refresh-SessionPath

    $dockerExe = Find-DockerDesktopExe
    $dockerCli = Get-Command docker -ErrorAction SilentlyContinue

    if ($null -eq $dockerCli -and $null -eq $dockerExe) {
        Install-DockerDesktop
        $dockerExe = Find-DockerDesktopExe
        $dockerCli = Get-Command docker -ErrorAction SilentlyContinue
    }

    if ($null -eq $dockerCli) {
        throw "Команда 'docker' по-прежнему не найдена после установки. Перезагрузите компьютер и запустите start_windows.bat повторно."
    }

    $composeRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "version")
    if ($composeRes.ExitCode -ne 0) {
        throw "Docker Compose v2 недоступен. Обновите Docker Desktop и повторите запуск."
    }

    if (-not (Test-DockerDaemon)) {
        if ($null -eq $dockerExe) {
            throw "Docker Engine не запущен, а файл Docker Desktop.exe не найден. Запустите Docker Desktop вручную."
        }
        Write-Host "Запускаем Docker Desktop..."
        Start-Process -FilePath $dockerExe | Out-Null
        Write-Warn "Если Docker Desktop открылся впервые и просит принять лицензию (Accept) — подтвердите окно на экране."

        $timeoutSec = 240
        $elapsed = 0
        while (-not (Test-DockerDaemon)) {
            if ($elapsed -ge $timeoutSec) {
                $wslStatus = Invoke-NativeQuiet -FilePath "wsl.exe" -Arguments @("--status")
                Write-Log "WSL status on timeout: $($wslStatus.Output)"
                throw "Docker Engine не запустился за $timeoutSec секунд. Проверьте, что в Docker Desktop принята лицензия, включён WSL 2 и виртуализация (VT-x / AMD-V) в BIOS. Лог: $LogFile"
            }
            Start-Sleep -Seconds 3
            $elapsed += 3
            Write-Host "." -NoNewline
        }
        Write-Host ""
    }

    Write-Ok "Docker Engine готов к работе."
}

function Resolve-ContainerAndPorts {
    param([string]$EnvPath)
    Write-Step "Проверка конфликтов контейнеров и портов"

    foreach ($cName in @("flowdow-web", "flowdow-db")) {
        $inspectRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @(
            "inspect", "-f", "{{index .Config.Labels `"com.docker.compose.project.working_dir`"}}", $cName
        )
        if ($inspectRes.ExitCode -eq 0 -and -not [string]::IsNullOrWhiteSpace($inspectRes.Output)) {
            $existingDir = $inspectRes.Output.Trim().TrimEnd('\', '/')
            $currentDirNorm = $ProjectRoot.TrimEnd('\', '/')
            $existingSlash = $existingDir.Replace('\', '/')
            $currentSlash = $currentDirNorm.Replace('\', '/')
            if ($existingSlash -ne $currentSlash) {
                throw "Контейнер '$cName' уже существует и привязан к другой папке ($existingDir). Остановите его командой 'docker compose down' в той папке перед запуском этой копии."
            }
        }
    }

    $webRunning = Invoke-NativeQuiet -FilePath "docker" -Arguments @("ps", "-q", "-f", "name=^flowdow-web$")
    $appPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Default "8000"
    $appPort = 8000
    [void][int]::TryParse($appPortRaw, [ref]$appPort)

    if ([string]::IsNullOrWhiteSpace($webRunning.Output) -and (Test-PortListening -Port $appPort)) {
        $freeWebPort = Find-FreePort -StartPort 8001 -EndPort 8030
        Write-Warn "Порт $appPort занят другим приложением. Переключаем Flowdow на порт $freeWebPort."
        Set-EnvValue -EnvPath $EnvPath -Key "APP_PORT" -Value "$freeWebPort"
        $appPort = $freeWebPort
    }

    $dbRunning = Invoke-NativeQuiet -FilePath "docker" -Arguments @("ps", "-q", "-f", "name=^flowdow-db$")
    $hostDbPortRaw = Get-EnvValue -EnvPath $EnvPath -Key "HOST_DB_PORT" -Default "5432"
    $hostDbPort = 5432
    [void][int]::TryParse($hostDbPortRaw, [ref]$hostDbPort)

    if ([string]::IsNullOrWhiteSpace($dbRunning.Output) -and (Test-PortListening -Port $hostDbPort)) {
        $freeDbPort = Find-FreePort -StartPort 5433 -EndPort 5460
        Write-Warn "Порт $hostDbPort занят (например, локальным PostgreSQL). Привязываем БД Docker к 127.0.0.1:$freeDbPort."
        Set-EnvValue -EnvPath $EnvPath -Key "HOST_DB_PORT" -Value "$freeDbPort"
    }

    Write-Ok "Порт веб-интерфейса: $appPort."
    return $appPort
}

function Wait-ForAppHealthy {
    param([int]$AppPort)
    Write-Step "Ожидание запуска базы данных и миграций"
    $healthUrl = "http://127.0.0.1:$AppPort/health/"
    $timeoutSec = 240
    $elapsed = 0

    while ($elapsed -lt $timeoutSec) {
        try {
            $resp = Invoke-WebRequest -Uri $healthUrl -TimeoutSec 4 -UseBasicParsing
            if ($resp.StatusCode -eq 200) {
                Write-Host ""
                Write-Ok "Сервер Flowdow готов и прошёл healthcheck ($healthUrl)."
                return
            }
        }
        catch {
            $state = Invoke-NativeQuiet -FilePath "docker" -Arguments @("inspect", "-f", "{{.State.Status}}", "flowdow-web")
            if ($state.ExitCode -eq 0 -and $state.Output -eq "exited") {
                Write-Host ""
                $logs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
                Write-Log $logs.Output
                Write-Host $logs.Output
                throw "Контейнер flowdow-web остановился с ошибкой. См. лог выше и файл $LogFile."
            }
        }
        Start-Sleep -Seconds 3
        $elapsed += 3
        Write-Host "." -NoNewline
    }

    Write-Host ""
    $tailLogs = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "logs", "--tail=40", "web", "db")
    Write-Log $tailLogs.Output
    Write-Host $tailLogs.Output
    throw "Приложение не ответило по адресу $healthUrl за $timeoutSec секунд."
}

function Ensure-AdminAccount {
    Write-Step "Проверка учётной записи администратора"

    $checkPy = "import os, django; os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings'); django.setup(); from django.contrib.auth import get_user_model; U = get_user_model(); print('YES' if U.objects.filter(is_active=True).filter(is_superuser=True).exists() or U.objects.filter(is_active=True, role='ADMIN').exists() else 'NO')"
    $checkRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "exec", "-T", "web", "python", "-c", $checkPy)
    if ($checkRes.ExitCode -eq 0 -and $checkRes.Output -match "YES") {
        Write-Ok "Администратор уже существует в базе данных."
        return
    }

    if ($SkipAdminPrompt) {
        Write-Warn "Администратор не найден (пропущено из-за -SkipAdminPrompt). Создайте его вручную: docker compose exec web python manage.py createsuperuser"
        return
    }

    Write-Host ""
    Write-Host "Первый запуск: создайте учётную запись администратора Flowdow." -ForegroundColor Yellow
    $username = Read-Host "Логин администратора [по умолчанию: admin]"
    if ([string]::IsNullOrWhiteSpace($username)) { $username = "admin" }

    $email = Read-Host "Email [по умолчанию: admin@flowdow.local]"
    if ([string]::IsNullOrWhiteSpace($email)) { $email = "admin@flowdow.local" }

    $createPy = @"
import json, os, sys, django
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
django.setup()
from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
payload = json.loads(sys.stdin.read())
User = get_user_model()
if User.objects.filter(username=payload['username']).exists():
    print('VALIDATION_ERROR:Пользователь с таким логином уже существует.')
    sys.exit(2)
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

    while ($true) {
        $sec1 = Read-Host "Пароль (минимум 8 символов)" -AsSecureString
        $sec2 = Read-Host "Повторите пароль" -AsSecureString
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
            Write-Warn "Пароль не может быть пустым."
            continue
        }
        if ($pass1 -ne $pass2) {
            Write-Warn "Пароли не совпадают. Попробуйте ещё раз."
            continue
        }

        $jsonPayload = (@{ username = $username.Trim(); email = $email.Trim(); password = $pass1 } | ConvertTo-Json -Compress)
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        try {
            $resOut = ($jsonPayload | & docker compose exec -T web python -c $createPy 2>&1) | Out-String
            $resCode = $LASTEXITCODE
        }
        finally {
            $ErrorActionPreference = $prevPref
        }

        if ($resCode -eq 0 -and $resOut -match "CREATED_OK") {
            Write-Ok "Администратор '$username' создан (роль: ADMIN)."
            break
        }
        elseif ($resOut -match "VALIDATION_ERROR:(.+)") {
            Write-Warn "Пароль не прошёл проверку безопасности: $($matches[1].Trim())"
        }
        else {
            throw "Не удалось создать администратора: $resOut"
        }
    }
}

try {
    "" | Set-Content -Path $LogFile -Encoding UTF8
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host "  Flowdow - Установка и запуск для Windows (Docker)  " -ForegroundColor Cyan
    Write-Host "=====================================================" -ForegroundColor Cyan
    Write-Host "Лог установки: $LogFile" -ForegroundColor DarkGray

    Write-Step "Проверка папки проекта и прав доступа"
    if ($ProjectRoot.StartsWith($env:TEMP, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Скрипт запущен из временной папки ($ProjectRoot). Распакуйте ZIP-архив, например в C:\Flowdow, и запустите снова."
    }
    foreach ($required in @("docker-compose.yml", "Dockerfile", ".env.example")) {
        if (-not (Test-Path (Join-Path $ProjectRoot $required))) {
            throw "Не найден файл '$required' в $ProjectRoot. Убедитесь, что архив распакован полностью."
        }
    }
    $probeFile = Join-Path $ProjectRoot ".flowdow_write_test.tmp"
    try {
        "ok" | Set-Content -Path $probeFile -Encoding ASCII
        Remove-Item -Path $probeFile -Force
    }
    catch {
        throw "Нет прав на запись в папку '$ProjectRoot'. Переместите проект в папку пользователя (например, C:\Flowdow) или запустите от имени администратора."
    }
    Write-Ok "Папка проекта проверена: $ProjectRoot"

    Ensure-DockerReady
    $envPath = Ensure-EnvironmentFile
    $appPort = Resolve-ContainerAndPorts -EnvPath $envPath

    Push-Location $ProjectRoot
    try {
        Write-Step "Сборка и запуск контейнеров Flowdow (PostgreSQL + Web)"
        Write-Host "При первом запуске скачиваются образы и устанавливаются пакеты (обычно 2-5 минут)..."
        & docker compose up -d --build
        if ($LASTEXITCODE -ne 0) {
            throw "Команда 'docker compose up -d --build' завершилась с ошибкой (код $LASTEXITCODE). Проверьте интернет-соединение, свободное место на диске и лог $LogFile."
        }

        Wait-ForAppHealthy -AppPort $appPort

        Write-Step "Проверка миграций базы данных"
        $migRes = Invoke-NativeQuiet -FilePath "docker" -Arguments @("compose", "exec", "-T", "web", "python", "manage.py", "migrate", "--noinput")
        if ($migRes.ExitCode -ne 0) {
            throw "Ошибка применения миграций: $($migRes.Output)"
        }
        Write-Ok "База данных и миграции в актуальном состоянии."

        Ensure-AdminAccount
    }
    finally {
        Pop-Location
    }

    $appUrl = "http://localhost:$appPort"
    Write-Host ""
    Write-Host "=====================================================" -ForegroundColor Green
    Write-Host "  Flowdow успешно запущен!                           " -ForegroundColor Green
    Write-Host "=====================================================" -ForegroundColor Green
    Write-Host "  Веб-интерфейс:       $appUrl"
    Write-Host "  Пользователи и роли: $appUrl/accounts/users/"
    Write-Host "  Журнал аудита:       $appUrl/audit/"
    Write-Host "  Остановить сервер:   docker compose down"
    Write-Host "  Лог установки:       $LogFile"
    Write-Host ""

    if (-not $NoBrowser) {
        Start-Process $appUrl | Out-Null
    }
    if (-not $NoPause) {
        [void](Read-Host "Нажмите Enter, чтобы закрыть это окно (приложение продолжит работать в фоне)")
    }
    exit 0
}
catch {
    Write-Host ""
    Write-Err $_.Exception.Message
    Write-Host ""
    Write-Host "Частые причины и решения:" -ForegroundColor Yellow
    Write-Host "  1. Если вы только что установили Docker / WSL 2 - перезагрузите Windows и снова запустите start_windows.bat."
    Write-Host "  2. Если Docker не запускается - проверьте, что в BIOS/UEFI включена виртуализация (VT-x / AMD-V / SVM)."
    Write-Host "  3. Если порт или сборка не проходят без Docker - используйте локальный запуск на Python + SQLite из README.md."
    Write-Host "  4. Полный журнал сохранён в: $LogFile"
    exit 1
}
