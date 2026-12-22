param(
    [switch]$NoBrowser = $true,
    [int]$ReadyTimeoutSeconds = 75
)

$ErrorActionPreference = "Stop"
. (Join-Path $PSScriptRoot "common_bmi.ps1")

$projectRoot = Get-BmiProjectRoot
$paths = Get-BmiPaths -ProjectRoot $projectRoot
$backendLog = Join-Path $paths.Logs "backend.log"
$backendErrorLog = Join-Path $paths.Logs "backend-error.log"
$dashboardLog = Join-Path $paths.Logs "dashboard.log"
$dashboardErrorLog = Join-Path $paths.Logs "dashboard-error.log"
$installStamp = Join-Path $paths.Runtime "installed-pyproject.sha256"

New-Item -ItemType Directory -Force -Path $paths.Logs, $paths.Runtime | Out-Null
Set-Location -LiteralPath $projectRoot

function Fail-Startup {
    param([string]$Message)
    Write-Host ""
    Write-Host "BMI could not start: $Message" -ForegroundColor Red
    Write-Host "`nLast backend log lines:" -ForegroundColor Yellow
    Get-BmiLogTail -Path $backendLog | ForEach-Object { Write-Host $_ }
    Get-BmiLogTail -Path $backendErrorLog | ForEach-Object { Write-Host $_ }
    Write-Host "`nLast dashboard log lines:" -ForegroundColor Yellow
    Get-BmiLogTail -Path $dashboardLog | ForEach-Object { Write-Host $_ }
    Get-BmiLogTail -Path $dashboardErrorLog | ForEach-Object { Write-Host $_ }
    exit 1
}

$state = Get-BmiState -StatePath $paths.State
if ($null -ne $state) {
    $backendAlive = Test-BmiProcess -ProcessId ([int]$state.backend_pid) `
        -ProjectRoot $projectRoot -ExpectedMarker "-m app.main" `
        -ExpectedStartUtc ([string]$state.backend_started_at)
    $dashboardAlive = Test-BmiProcess -ProcessId ([int]$state.dashboard_pid) `
        -ProjectRoot $projectRoot -ExpectedMarker "-m streamlit" `
        -ExpectedStartUtc ([string]$state.dashboard_started_at)
    if ($backendAlive -and $dashboardAlive) {
        if (Wait-BmiHttp -Url "http://127.0.0.1:8000/health" -TimeoutSeconds 5) {
            # Python launchers on Windows may create a child that owns the listening port.
            # Migrate older state to the actual service PIDs after HTTP readiness proves identity.
            $backendOwner = Get-BmiPortOwner -Port 8000
            $dashboardOwner = Get-BmiPortOwner -Port 8501
            if ($backendOwner -gt 0 -and $dashboardOwner -gt 0) {
                $backendProcess = Get-Process -Id $backendOwner -ErrorAction Stop
                $dashboardProcess = Get-Process -Id $dashboardOwner -ErrorAction Stop
                $state.backend_pid = $backendOwner
                $state.dashboard_pid = $dashboardOwner
                $state.backend_started_at = $backendProcess.StartTime.ToUniversalTime().ToString("o")
                $state.dashboard_started_at = $dashboardProcess.StartTime.ToUniversalTime().ToString("o")
                $state | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $paths.State
            }
            Write-Host "Binance Market Intelligence is already running." -ForegroundColor Green
            Write-Host "Dashboard: http://127.0.0.1:8501"
            if (-not $NoBrowser) { Start-Process "http://127.0.0.1:8501" }
            exit 0
        }
    }
}

foreach ($port in @(8000, 8501)) {
    $owner = Get-BmiPortOwner -Port $port
    if ($owner -ne 0) {
        $sameProject = $false
        if ($null -ne $state) {
            $sameProject = ($owner -eq [int]$state.backend_pid) -or
                ($owner -eq [int]$state.dashboard_pid)
        }
        if (-not $sameProject) {
            Fail-Startup "Port $port is used by PID $owner. Close that program or change its port; it was not terminated."
        }
    }
}

if (-not (Test-Path -LiteralPath $paths.Python)) {
    $launcher = Get-Command py.exe -ErrorAction SilentlyContinue
    $python = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($null -ne $launcher) {
        & $launcher.Source -3 -m venv ".venv"
    } elseif ($null -ne $python) {
        & $python.Source -m venv ".venv"
    } else {
        Fail-Startup "Python 3.11 or newer was not found. Install Python and enable the py launcher."
    }
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $paths.Python)) {
        Fail-Startup "The virtual environment could not be created."
    }
}

$versionText = & $paths.Python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"
if ($LASTEXITCODE -ne 0) { Fail-Startup "The existing virtual environment is not usable." }
$versionParts = $versionText.Trim().Split(".")
if ([int]$versionParts[0] -lt 3 -or
    ([int]$versionParts[0] -eq 3 -and [int]$versionParts[1] -lt 11)) {
    Fail-Startup "Python $versionText is too old. Python 3.11 or newer is required."
}

$pyprojectHash = (Get-FileHash -Algorithm SHA256 -LiteralPath (Join-Path $projectRoot "pyproject.toml")).Hash
$installedHash = ""
if (Test-Path -LiteralPath $installStamp) {
    $installedHash = (Get-Content -Raw -LiteralPath $installStamp).Trim()
}
$importsOk = $false
& $paths.Python -c "import app, fastapi, streamlit, sqlalchemy, httpx, websockets" 2>$null
if ($LASTEXITCODE -eq 0) { $importsOk = $true }
if (-not $importsOk -or $installedHash -ne $pyprojectHash) {
    Write-Host "Installing or updating project dependencies (first run or dependency change)..."
    & $paths.Python -m pip install -e .
    if ($LASTEXITCODE -ne 0) { Fail-Startup "Dependency installation failed." }
    Set-Content -Encoding ASCII -NoNewline -LiteralPath $installStamp -Value $pyprojectHash
}

$envPath = Join-Path $projectRoot ".env"
if (-not (Test-Path -LiteralPath $envPath)) {
    Copy-Item -LiteralPath (Join-Path $projectRoot ".env.example") -Destination $envPath
}
$envLines = [System.Collections.Generic.List[string]](Get-Content -Encoding UTF8 -LiteralPath $envPath)
$watchIndex = -1
$watchValid = $false
for ($i = 0; $i -lt $envLines.Count; $i++) {
    if ($envLines[$i] -match '^\s*WATCHLIST\s*=(.*)$') {
        $watchIndex = $i
        try {
            $watch = $Matches[1].Trim() | ConvertFrom-Json
            $items = @($watch)
            $watchValid = $items.Count -gt 0
            foreach ($item in $items) {
                if ($item -isnot [string] -or $item -notmatch '^[A-Za-z0-9]{2,20}$') {
                    $watchValid = $false
                }
            }
        } catch {
            $watchValid = $false
        }
        break
    }
}
if (-not $watchValid) {
    $defaultWatch = 'WATCHLIST=["BTCUSDT","ETHUSDT","SOLUSDT","ALLOUSDT"]'
    if ($watchIndex -ge 0) { $envLines[$watchIndex] = $defaultWatch }
    else { $envLines.Add($defaultWatch) }
    $utf8WithoutBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllLines($envPath, $envLines, $utf8WithoutBom)
    Write-Host "WATCHLIST was missing or invalid and was set to the safe default."
}

Set-Content -Encoding UTF8 -LiteralPath $backendLog -Value ""
Set-Content -Encoding UTF8 -LiteralPath $backendErrorLog -Value ""
Set-Content -Encoding UTF8 -LiteralPath $dashboardLog -Value ""
Set-Content -Encoding UTF8 -LiteralPath $dashboardErrorLog -Value ""

$backend = Start-Process -FilePath $paths.Python -ArgumentList @("-m", "app.main") `
    -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $backendLog -RedirectStandardError $backendErrorLog

if (-not (Wait-BmiHttp -Url "http://127.0.0.1:8000/health" -TimeoutSeconds $ReadyTimeoutSeconds)) {
    if (-not $backend.HasExited) { Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue }
    Fail-Startup "Backend did not answer /health within $ReadyTimeoutSeconds seconds."
}

$dashboardArgs = @(
    "-m", "streamlit", "run", "dashboard\app.py",
    "--server.address=127.0.0.1", "--server.port=8501",
    "--server.headless=true", "--browser.gatherUsageStats=false"
)
$dashboard = Start-Process -FilePath $paths.Python -ArgumentList $dashboardArgs `
    -WorkingDirectory $projectRoot -WindowStyle Hidden -PassThru `
    -RedirectStandardOutput $dashboardLog -RedirectStandardError $dashboardErrorLog

if (-not (Wait-BmiHttp -Url "http://127.0.0.1:8501" -TimeoutSeconds $ReadyTimeoutSeconds)) {
    if (-not $dashboard.HasExited) { Stop-Process -Id $dashboard.Id -Force -ErrorAction SilentlyContinue }
    if (-not $backend.HasExited) { Stop-Process -Id $backend.Id -Force -ErrorAction SilentlyContinue }
    Fail-Startup "Dashboard did not answer within $ReadyTimeoutSeconds seconds."
}

$backendOwner = Get-BmiPortOwner -Port 8000
$dashboardOwner = Get-BmiPortOwner -Port 8501
if ($backendOwner -le 0) { $backendOwner = $backend.Id }
if ($dashboardOwner -le 0) { $dashboardOwner = $dashboard.Id }
$backendService = Get-Process -Id $backendOwner -ErrorAction Stop
$dashboardService = Get-Process -Id $dashboardOwner -ErrorAction Stop
$newState = [ordered]@{
    project_root = $projectRoot
    backend_pid = $backendOwner
    dashboard_pid = $dashboardOwner
    backend_started_at = $backendService.StartTime.ToUniversalTime().ToString("o")
    dashboard_started_at = $dashboardService.StartTime.ToUniversalTime().ToString("o")
    started_at = (Get-Date).ToUniversalTime().ToString("o")
    backend_url = "http://127.0.0.1:8000"
    dashboard_url = "http://127.0.0.1:8501"
}
$newState | ConvertTo-Json | Set-Content -Encoding UTF8 -LiteralPath $paths.State

if (-not $NoBrowser) { Start-Process "http://127.0.0.1:8501" }
Write-Host ""
Write-Host "Binance Market Intelligence is running." -ForegroundColor Green
Write-Host "Dashboard : http://127.0.0.1:8501"
Write-Host "Health    : http://127.0.0.1:8000/health"
Write-Host "API Docs  : http://127.0.0.1:8000/docs"
Write-Host "Logs      : $($paths.Logs)"
Write-Host "Use STOP_BMI.bat when you finish."
exit 0
