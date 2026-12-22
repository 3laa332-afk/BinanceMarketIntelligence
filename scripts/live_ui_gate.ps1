param(
    [int]$BackendPort = 8954,
    [int]$DashboardPort = 8955,
    [int]$DebugPort = 8956,
    [int]$DurationMinutes = 10,
    [string]$RunTag = "live-ui-gate"
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$python = Join-Path $project ".venv\Scripts\python.exe"
$streamlit = Join-Path $project ".venv\Scripts\streamlit.exe"
$edge = "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
$logs = Join-Path $project "logs"
$data = Join-Path $project "data"
$profile = Join-Path $logs "$RunTag-edge-profile"
$resultFile = Join-Path $logs "$RunTag-result.json"
$progressFile = Join-Path $logs "$RunTag-progress.jsonl"
$databaseName = "$($RunTag.Replace('-', '_')).db"
New-Item -ItemType Directory -Force -Path $logs, $data | Out-Null

foreach ($port in @($BackendPort, $DashboardPort, $DebugPort)) {
    if (Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue) {
        throw "Test port $port is already in use."
    }
}

$backendLauncher = $null
$dashboardLauncher = $null
$backendService = $null
$dashboardService = $null
$browser = $null
$browserPids = @()
$measurements = [System.Collections.Generic.List[object]]::new()
try {
    $env:DATABASE_URL = "sqlite+aiosqlite:///./data/$databaseName"
    $env:API_HOST = "127.0.0.1"
    $env:API_PORT = "$BackendPort"
    $env:BMI_API_URL = "http://127.0.0.1:$BackendPort"
    $backendLauncher = Start-Process -FilePath $python `
        -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort") `
        -WorkingDirectory $project -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$RunTag-backend.log") `
        -RedirectStandardError (Join-Path $logs "$RunTag-backend-error.log")
    $dashboardLauncher = Start-Process -FilePath $streamlit `
        -ArgumentList @(
            "run", "dashboard\app.py", "--server.headless=true",
            "--server.address=127.0.0.1", "--server.port=$DashboardPort",
            "--browser.gatherUsageStats=false"
        ) -WorkingDirectory $project -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $logs "$RunTag-dashboard.log") `
        -RedirectStandardError (Join-Path $logs "$RunTag-dashboard-error.log")

    for ($attempt = 0; $attempt -lt 120; $attempt++) {
        try {
            $health = Invoke-RestMethod "http://127.0.0.1:$BackendPort/health" -TimeoutSec 3
            $dashboardHealth = Invoke-WebRequest -UseBasicParsing `
                "http://127.0.0.1:$DashboardPort/_stcore/health" -TimeoutSec 3
            if ($health -and $dashboardHealth.StatusCode -eq 200) { break }
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    $backendOwner = (
        Get-NetTCPConnection -LocalPort $BackendPort -State Listen |
        Select-Object -First 1
    ).OwningProcess
    $dashboardOwner = (
        Get-NetTCPConnection -LocalPort $DashboardPort -State Listen |
        Select-Object -First 1
    ).OwningProcess
    $backendService = Get-Process -Id $backendOwner
    $dashboardService = Get-Process -Id $dashboardOwner
    $browser = Start-Process -FilePath $edge -ArgumentList @(
        "--headless=new",
        "--disable-gpu",
        "--remote-debugging-port=$DebugPort",
        "--user-data-dir=$profile",
        "--window-size=1440,1200",
        "http://127.0.0.1:$DashboardPort"
    ) -WindowStyle Hidden -PassThru
    for ($attempt = 0; $attempt -lt 30; $attempt++) {
        try {
            $null = Invoke-RestMethod "http://127.0.0.1:$DebugPort/json/list" -TimeoutSec 2
            break
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    $browserPids = @(
        Get-CimInstance Win32_Process |
        Where-Object { $_.CommandLine -like "*$profile*" } |
        Select-Object -ExpandProperty ProcessId
    )
    $startedAt = Get-Date
    foreach ($minute in 1..$DurationMinutes) {
        $target = $startedAt.AddMinutes($minute)
        while ((Get-Date) -lt $target) { Start-Sleep -Seconds 2 }
        Write-Output "LIVE_UI_MINUTE=$minute"
        if ($minute -notin @(1, 3, 5, 10)) { continue }
        $pageState = (
            & $python (Join-Path $PSScriptRoot "cdp_page_text.py") "$DebugPort"
        ) | ConvertFrom-Json
        $health = Invoke-RestMethod "http://127.0.0.1:$BackendPort/health" -TimeoutSec 5
        $streams = Invoke-RestMethod "http://127.0.0.1:$BackendPort/diagnostics/streams" -TimeoutSec 5
        $queues = Invoke-RestMethod "http://127.0.0.1:$BackendPort/diagnostics/queues" -TimeoutSec 5
        $basis = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/basis/BTCUSDT" -TimeoutSec 5
        $market = Invoke-RestMethod "http://127.0.0.1:$BackendPort/market/BTCUSDT" -TimeoutSec 5
        $dashboardHttp = (
            Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$DashboardPort" -TimeoutSec 5
        ).StatusCode
        $streamTotals = $streams.stream_totals
        $measurement = [ordered]@{
            minute = $minute
            measured_at = (Get-Date).ToUniversalTime().ToString("o")
            ui_cycle = $pageState.cycle
            ui_refresh_time = $pageState.ui_time
            dashboard_api_requests = $pageState.requests
            messages = $health.messages
            last_message = $health.last_message
            btc_spot_price = $market.markets.spot.price
            btc_futures_price = $market.markets.futures.price
            btc_spot_update = $market.markets.spot.last_update
            btc_futures_update = $market.markets.futures.last_update
            basis_pct = $basis.basis_pct
            basis_updated_at = $basis.updated_at
            basis_samples = $basis.sample_count
            queue_size = $queues.size
            depth_queue_size = $queues.depth_size
            pending_trade_batches = $queues.pending_trade_batches
            queue_dropped_total = $queues.queue_dropped_total
            storage_queue = $queues.storage.size
            storage_high_watermark = $queues.storage.high_watermark
            critical_drops = (
                $streamTotals |
                Where-Object { $_.stream -in @("aggTrade", "depthUpdate", "forceOrder") } |
                Measure-Object dropped -Sum
            ).Sum
            dashboard_http = $dashboardHttp
            backend_memory_mb = [math]::Round(
                (Get-Process -Id $backendService.Id).WorkingSet64 / 1MB, 2
            )
            dashboard_memory_mb = [math]::Round(
                (Get-Process -Id $dashboardService.Id).WorkingSet64 / 1MB, 2
            )
            body_has_symbol = $pageState.has_symbol
            body_has_live_status = $pageState.has_live_status
        }
        $measurements.Add($measurement)
        $measurement | ConvertTo-Json -Depth 8 -Compress |
            Add-Content -Encoding utf8 $progressFile
        Write-Output (
            "LIVE_UI_MEASUREMENT=$minute CYCLE=$($measurement.ui_cycle) " +
            "MESSAGES=$($measurement.messages) DROPS=$($measurement.critical_drops)"
        )
    }
    [ordered]@{
        started_at = $startedAt.ToUniversalTime().ToString("o")
        finished_at = (Get-Date).ToUniversalTime().ToString("o")
        duration_minutes = $DurationMinutes
        measurements = $measurements
    } | ConvertTo-Json -Depth 10 | Set-Content -Encoding utf8 $resultFile
} finally {
    foreach ($processId in $browserPids) {
        Stop-Process -Id $processId -Force -ErrorAction SilentlyContinue
    }
    foreach ($process in @(
        $browser, $dashboardService, $backendService, $dashboardLauncher, $backendLauncher
    )) {
        if ($null -ne $process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
