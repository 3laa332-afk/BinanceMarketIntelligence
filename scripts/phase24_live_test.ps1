param(
    [int]$BackendPort = 8894,
    [int]$DashboardPort = 8895,
    [int]$DurationMinutes = 10,
    [string]$RunTag = "phase24-live"
)

$ErrorActionPreference = "Stop"
$project = Split-Path -Parent $PSScriptRoot
$logs = Join-Path $project "logs"
$data = Join-Path $project "data"
$progressFile = Join-Path $logs "$RunTag-progress.jsonl"
$resultFile = Join-Path $logs "$RunTag-result.json"
$backendLog = Join-Path $logs "$RunTag-backend.log"
$backendError = Join-Path $logs "$RunTag-backend-error.log"
$dashboardLog = Join-Path $logs "$RunTag-dashboard.log"
$dashboardError = Join-Path $logs "$RunTag-dashboard-error.log"
$databaseFile = Join-Path $data "$($RunTag.Replace('-', '_')).db"

New-Item -ItemType Directory -Force -Path $logs, $data | Out-Null
foreach ($port in @($BackendPort, $DashboardPort)) {
    $listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    if ($listener) {
        throw "Test port $port is already owned by PID $($listener.OwningProcess)."
    }
}

$backend = $null
$dashboard = $null
$backendService = $null
$dashboardService = $null
$measurements = [System.Collections.Generic.List[object]]::new()
$startedAt = Get-Date
try {
    $env:DATABASE_URL = "sqlite+aiosqlite:///./data/$($RunTag.Replace('-', '_')).db"
    $env:API_HOST = "127.0.0.1"
    $env:API_PORT = "$BackendPort"
    $env:BMI_API_URL = "http://127.0.0.1:$BackendPort"
    $backend = Start-Process -FilePath (Join-Path $project ".venv\Scripts\python.exe") `
        -ArgumentList @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "$BackendPort") `
        -WorkingDirectory $project -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $backendLog -RedirectStandardError $backendError
    $dashboard = Start-Process -FilePath (Join-Path $project ".venv\Scripts\streamlit.exe") `
        -ArgumentList @("run", "dashboard\app.py", "--server.headless=true", "--server.address=127.0.0.1", "--server.port=$DashboardPort", "--browser.gatherUsageStats=false") `
        -WorkingDirectory $project -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $dashboardLog -RedirectStandardError $dashboardError

    $ready = $false
    for ($attempt = 0; $attempt -lt 120; $attempt++) {
        if ($backend.HasExited -or $dashboard.HasExited) {
            throw "An isolated service exited during startup."
        }
        try {
            $health = Invoke-RestMethod "http://127.0.0.1:$BackendPort/health" -TimeoutSec 3
            $dashboardHttp = Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$DashboardPort" -TimeoutSec 3
            if ($health -and $dashboardHttp.StatusCode -eq 200) {
                $ready = $true
                break
            }
        } catch {
            Start-Sleep -Seconds 1
        }
    }
    if (-not $ready) {
        throw "Isolated services did not become ready within 120 seconds."
    }
    $backendOwner = (
        Get-NetTCPConnection -LocalPort $BackendPort -State Listen -ErrorAction Stop |
        Select-Object -First 1
    ).OwningProcess
    $dashboardOwner = (
        Get-NetTCPConnection -LocalPort $DashboardPort -State Listen -ErrorAction Stop |
        Select-Object -First 1
    ).OwningProcess
    $backendService = Get-Process -Id $backendOwner
    $dashboardService = Get-Process -Id $dashboardOwner
    $startedAt = Get-Date

    for ($minute = 1; $minute -le $DurationMinutes; $minute++) {
        $target = $startedAt.AddMinutes($minute)
        while ((Get-Date) -lt $target) {
            Start-Sleep -Seconds 2
        }
        Write-Output "PHASE24_PROGRESS_MINUTE=$minute"
        if ($minute -notin @(1, 3, 5, 10)) {
            continue
        }
        $health = Invoke-RestMethod "http://127.0.0.1:$BackendPort/health" -TimeoutSec 10
        $stats = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/stats" -TimeoutSec 10
        $diagnostics = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/diagnostics" -TimeoutSec 10
        $streams = Invoke-RestMethod "http://127.0.0.1:$BackendPort/diagnostics/streams" -TimeoutSec 10
        $queues = Invoke-RestMethod "http://127.0.0.1:$BackendPort/diagnostics/queues" -TimeoutSec 10
        $books = Invoke-RestMethod "http://127.0.0.1:$BackendPort/diagnostics/orderbooks" -TimeoutSec 10
        $states = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/states?limit=500" -TimeoutSec 10
        $basis = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/basis?limit=500" -TimeoutSec 10
        $leadLag = Invoke-RestMethod "http://127.0.0.1:$BackendPort/cross-market/lead-lag?window=60&limit=500" -TimeoutSec 10
        $dashboardStatus = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$DashboardPort" -TimeoutSec 10).StatusCode
        $backendProcess = Get-Process -Id $backendService.Id
        $dashboardProcess = Get-Process -Id $dashboardService.Id
        $measurement = [ordered]@{
            minute = $minute
            measured_at = (Get-Date).ToUniversalTime().ToString("o")
            health_status = $health.status
            websocket_live = $health.websocket_live
            messages = $health.messages
            comparable_pairs_total = $stats.comparable_pairs_total
            basis_pairs_ready = $stats.basis_pairs_ready
            basis_pairs_warming_up = $stats.basis_pairs_warming_up
            basis_pairs_stale_spot = $stats.basis_pairs_stale_spot
            basis_pairs_stale_futures = $stats.basis_pairs_stale_futures
            basis_pairs_timestamp_mismatch = $stats.basis_pairs_timestamp_mismatch
            basis_pairs_live_sources = $stats.basis_pairs_live_sources
            basis_ready_percent_of_live = if ($stats.basis_pairs_live_sources) {
                [math]::Round(100 * $stats.basis_pairs_ready / $stats.basis_pairs_live_sources, 2)
            } else { 0 }
            lead_lag_eligible_pairs = $stats.lead_lag_eligible_pairs
            lead_lag_pairs_warming_up = $stats.lead_lag_pairs_warming_up
            lead_lag_pairs_ready = $stats.lead_lag_pairs_ready
            lead_lag_pairs_inconclusive = $stats.lead_lag_pairs_inconclusive
            lead_lag_pairs_rejected_coverage = $stats.lead_lag_pairs_rejected_coverage
            lead_lag_pairs_rejected_samples = $stats.lead_lag_pairs_rejected_samples
            lead_lag_pairs_rejected_stability = $stats.lead_lag_pairs_rejected_stability
            spot_leads = $stats.spot_leads
            futures_leads = $stats.futures_leads
            synchronous = $stats.synchronous
            event_time_skew_seconds = $stats.event_time_skew_seconds
            spot_source_age_seconds = $stats.spot_source_age_seconds
            futures_source_age_seconds = $stats.futures_source_age_seconds
            received = $diagnostics.received
            processed = $diagnostics.processed
            pending = $diagnostics.pending
            dropped = $diagnostics.dropped
            coalesced = $diagnostics.coalesced
            queue_high_watermark = $diagnostics.high_watermark
            calculation_latency_ms = $diagnostics.calculation_latency_ms
            storage_errors = $diagnostics.storage_errors
            storage_queue = $queues.storage.size
            storage_high_watermark = $queues.storage.high_watermark
            synchronized_books = $books.synchronized
            required_books = $books.requested
            true_sequence_gaps = $books.true_sequence_gaps
            resync_count = $books.resync_count
            backend_memory_mb = [math]::Round($backendProcess.WorkingSet64 / 1MB, 2)
            dashboard_memory_mb = [math]::Round($dashboardProcess.WorkingSet64 / 1MB, 2)
            dashboard_http = $dashboardStatus
            stream_totals = $streams.stream_totals
            ready_basis_examples = @(
                $basis.items | Where-Object { $_.basis.readiness -eq "ready" } |
                Select-Object -First 10
            )
            ready_lead_lag_examples = @(
                $leadLag.items | Where-Object { $_.lead_lag.readiness -eq "ready" } |
                Select-Object -First 10
            )
            lead_lag_rejection_examples = @(
                $leadLag.items | Where-Object { $_.lead_lag.readiness -ne "ready" } |
                Select-Object -First 10
            )
            states_count = $states.count
        }
        $measurements.Add($measurement)
        $measurement | ConvertTo-Json -Depth 12 -Compress | Add-Content -Encoding utf8 $progressFile
        Write-Output "PHASE24_MEASUREMENT=$minute COMPARABLE=$($stats.comparable_pairs_total) BASIS_READY=$($stats.basis_pairs_ready) LEAD_READY=$($stats.lead_lag_pairs_ready) DROPS=$($diagnostics.dropped)"
    }
    [ordered]@{
        started_at = $startedAt.ToUniversalTime().ToString("o")
        finished_at = (Get-Date).ToUniversalTime().ToString("o")
        duration_minutes = $DurationMinutes
        backend_pid = $backendService.Id
        dashboard_pid = $dashboardService.Id
        backend_launcher_pid = $backend.Id
        dashboard_launcher_pid = $dashboard.Id
        database = $databaseFile
        measurements = $measurements
    } | ConvertTo-Json -Depth 14 | Set-Content -Encoding utf8 $resultFile
} finally {
    foreach ($process in @($dashboardService, $backendService, $dashboard, $backend)) {
        if ($null -ne $process -and -not $process.HasExited) {
            Stop-Process -Id $process.Id -Force -ErrorAction SilentlyContinue
            $process.WaitForExit(5000) | Out-Null
        }
    }
}
