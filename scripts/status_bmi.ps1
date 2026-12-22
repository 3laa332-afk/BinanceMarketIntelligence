$ErrorActionPreference = "Continue"
. (Join-Path $PSScriptRoot "common_bmi.ps1")
$projectRoot = Get-BmiProjectRoot
$paths = Get-BmiPaths -ProjectRoot $projectRoot
$state = Get-BmiState -StatePath $paths.State

$backendPid = 0
$dashboardPid = 0
$startedAt = "(unknown)"
if ($null -ne $state) {
    $backendPid = [int]$state.backend_pid
    $dashboardPid = [int]$state.dashboard_pid
    $startedAt = [string]$state.started_at
}
$backendAlive = Test-BmiProcess -ProcessId $backendPid -ProjectRoot $projectRoot `
    -ExpectedMarker "-m app.main" `
    -ExpectedStartUtc $(if ($null -ne $state) { [string]$state.backend_started_at } else { "" })
$dashboardAlive = Test-BmiProcess -ProcessId $dashboardPid -ProjectRoot $projectRoot `
    -ExpectedMarker "-m streamlit" `
    -ExpectedStartUtc $(if ($null -ne $state) { [string]$state.dashboard_started_at } else { "" })
$healthOk = Wait-BmiHttp -Url "http://127.0.0.1:8000/health" -TimeoutSeconds 4
$port8000 = Get-BmiPortOwner -Port 8000
$port8501 = Get-BmiPortOwner -Port 8501

Write-Host "Binance Market Intelligence status" -ForegroundColor Cyan
Write-Host "Backend process : $backendAlive (PID: $backendPid)"
Write-Host "Dashboard       : $dashboardAlive (PID: $dashboardPid)"
Write-Host "Health endpoint : $healthOk"
Write-Host "Port 8000 owner : $port8000"
Write-Host "Port 8501 owner : $port8501"
Write-Host "Last start UTC  : $startedAt"
Write-Host ""
Write-Host "Dashboard : http://127.0.0.1:8501"
Write-Host "Health    : http://127.0.0.1:8000/health"
Write-Host "API Docs  : http://127.0.0.1:8000/docs"
Write-Host "Logs      : $($paths.Logs)"
