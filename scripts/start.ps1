# Starts all of TaskPilot. Run it through "TaskPilot.bat" in the project root.
# The app processes share this console, so closing the window stops them.
# The database and Valkey keep running in Docker.
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
$backend = Join-Path $root 'backend'
$frontend = Join-Path $root 'frontend'
$logs = Join-Path $root 'logs'
$python = Join-Path $backend '.venv\Scripts\python.exe'
$apiPort = 8080      # must match BACKEND_URL in frontend/.env.local
$readyUrl = "http://127.0.0.1:$apiPort/api/v1/ready"
$appUrl = 'http://localhost:3000'
$apps = @()

function Write-Step($text) { Write-Host "`n> $text" -ForegroundColor Cyan }

function Test-Url($url, $timeout = 5) {
    try { (Invoke-WebRequest $url -UseBasicParsing -TimeoutSec $timeout).StatusCode -eq 200 } catch { $false }
}

function Test-Port($port) {
    [bool](Get-NetTCPConnection -State Listen -LocalPort $port -ErrorAction SilentlyContinue)
}

function Test-Docker {
    # The Docker command can hang while Docker Desktop is starting, so limit the wait.
    $p = Start-Process cmd.exe '/c docker info >nul 2>&1' -WindowStyle Hidden -PassThru
    $null = $p.Handle
    if (-not $p.WaitForExit(10000)) { cmd /c "taskkill /T /F /PID $($p.Id) >nul 2>&1"; return $false }
    $p.ExitCode -eq 0
}

function Start-App($name, $exe, $arguments, $dir) {
    $p = Start-Process $exe $arguments -WorkingDirectory $dir -NoNewWindow -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$name.log") `
        -RedirectStandardError (Join-Path $logs "$name.error.log")
    $null = $p.Handle
    [pscustomobject]@{ Name = $name; Process = $p; Reported = $false }
}

function Wait-App($app, $url, $seconds) {
    $end = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $end) {
        if ($app.Process.HasExited) { throw "The $($app.Name) stopped while starting. See logs\$($app.Name).error.log and logs\$($app.Name).log" }
        if (Test-Url $url 30) { return }
        Start-Sleep 1
    }
    throw "The $($app.Name) did not start in time. See the files in $logs"
}

try {
    Write-Host 'TaskPilot AI' -ForegroundColor Green

    if ((Test-Url $readyUrl) -and (Test-Url $appUrl 30)) {
        Write-Host 'TaskPilot is already running. Opening it.'
        Start-Process $appUrl
        exit 0
    }

    foreach ($file in $python, "$backend\.env", "$frontend\.env.local", "$frontend\node_modules\next\dist\bin\next") {
        if (-not (Test-Path $file)) { throw "Missing: $file`nDo the first-time setup in README.md, then try again." }
    }
    foreach ($port in $apiPort, 3000) {
        if (Test-Port $port) { throw "Port $port is already used by another program. Close that program and try again." }
    }
    $null = New-Item -ItemType Directory -Force $logs

    Write-Step 'Docker'
    if (-not (Test-Docker)) {
        $desktop = Join-Path $env:ProgramFiles 'Docker\Docker\Docker Desktop.exe'
        if (-not (Test-Path $desktop)) { throw 'Docker Desktop is not installed.' }
        Write-Host 'Starting Docker Desktop. This can take a few minutes.'
        Start-Process $desktop
        $end = (Get-Date).AddMinutes(5)
        while (-not (Test-Docker)) {
            if ((Get-Date) -gt $end) { throw 'Docker did not start within 5 minutes. Open Docker Desktop to see why.' }
            Start-Sleep 3
        }
    }

    Write-Step 'Database and Valkey'
    # cmd keeps Docker's progress output from being treated as a PowerShell error.
    cmd /c "docker compose -f `"$root\docker-compose.yml`" up -d --wait db redis 2>&1"
    if ($LASTEXITCODE -ne 0) { throw 'The database or Valkey did not start.' }

    Write-Step 'Database updates'
    Push-Location $backend
    cmd /c "`"$python`" -m alembic upgrade head > `"$logs\migrations.log`" 2>&1"
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { throw 'Updating the database failed. See logs\migrations.log' }

    Write-Step 'Ollama (local AI)'
    if (-not (Test-Url 'http://127.0.0.1:11434/api/version')) {
        $ollama = Join-Path $env:LOCALAPPDATA 'Programs\Ollama\ollama app.exe'
        if (Test-Path $ollama) { Start-Process $ollama -WindowStyle Minimized }
        else { Write-Host 'Ollama is not installed. TaskPilot will use its built-in rules.' -ForegroundColor Yellow }
    }

    Write-Step 'TaskPilot'
    $env:PYTHONUNBUFFERED = '1'
    $env:PYTHONUTF8 = '1'
    $api = Start-App 'backend' $python "-m uvicorn app.main:app --host 127.0.0.1 --port $apiPort" $backend
    $apps += $api
    $web = Start-App 'frontend' 'node.exe' 'node_modules/next/dist/bin/next dev -p 3000' $frontend
    $apps += $web
    $apps += Start-App 'scheduler' $python '-m app.workers.scheduler' $backend
    $apps += Start-App 'worker' $python '-m celery -A app.workers.celery_app:celery_app worker --loglevel=info --pool=solo' $backend
    Wait-App $api $readyUrl 120
    Wait-App $web $appUrl 180

    Start-Process $appUrl
    Write-Host "`nTaskPilot is running at $appUrl" -ForegroundColor Green
    Write-Host 'Keep this window open. Close it to stop TaskPilot.'
    Write-Host "Logs: $logs"

    while ($true) {
        $Host.UI.RawUI.WindowTitle = 'TaskPilot AI - close to stop'   # Next.js renames the window
        Start-Sleep 3
        foreach ($app in $apps) {
            if ($app.Process.HasExited -and -not $app.Reported) {
                $app.Reported = $true
                Write-Host "The $($app.Name) stopped. See logs\$($app.Name).error.log" -ForegroundColor Red
            }
        }
    }
}
catch {
    Write-Host "`nTaskPilot could not start." -ForegroundColor Red
    Write-Host $_.Exception.Message -ForegroundColor Red
    exit 1
}
finally {
    foreach ($app in $apps) {
        if (-not $app.Process.HasExited) { cmd /c "taskkill /T /F /PID $($app.Process.Id) >nul 2>&1" }
    }
}
