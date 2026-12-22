param([switch]$Quiet)

$ErrorActionPreference = "Continue"
. (Join-Path $PSScriptRoot "common_bmi.ps1")
$projectRoot = Get-BmiProjectRoot
$paths = Get-BmiPaths -ProjectRoot $projectRoot
$state = Get-BmiState -StatePath $paths.State

if ($null -eq $state) {
    if (-not $Quiet) { Write-Host "Binance Market Intelligence is not running." -ForegroundColor Yellow }
    exit 0
}

$targets = @(
    @{
        Name = "Dashboard"; Pid = [int]$state.dashboard_pid; Marker = "-m streamlit"
        Started = [string]$state.dashboard_started_at
    },
    @{
        Name = "Backend"; Pid = [int]$state.backend_pid; Marker = "-m app.main"
        Started = [string]$state.backend_started_at
    }
)
$failed = $false
foreach ($target in $targets) {
    if (-not (Test-BmiProcess -ProcessId $target.Pid -ProjectRoot $projectRoot `
        -ExpectedMarker $target.Marker -ExpectedStartUtc $target.Started)) {
        continue
    }
    $process = Get-Process -Id $target.Pid -ErrorAction SilentlyContinue
    if ($null -eq $process) { continue }

    # Background services normally have no main window, but attempt a cooperative close first.
    $null = $process.CloseMainWindow()
    try { Wait-Process -Id $target.Pid -Timeout 5 -ErrorAction Stop } catch {}

    if (Get-Process -Id $target.Pid -ErrorAction SilentlyContinue) {
        Stop-Process -Id $target.Pid -ErrorAction SilentlyContinue
        try { Wait-Process -Id $target.Pid -Timeout 5 -ErrorAction Stop } catch {}
    }
    if (Get-Process -Id $target.Pid -ErrorAction SilentlyContinue) {
        Stop-Process -Id $target.Pid -Force -ErrorAction SilentlyContinue
        try { Wait-Process -Id $target.Pid -Timeout 3 -ErrorAction Stop } catch {}
    }
    if (Get-Process -Id $target.Pid -ErrorAction SilentlyContinue) {
        Write-Host "$($target.Name) PID $($target.Pid) could not be stopped." -ForegroundColor Red
        $failed = $true
    }
}

$portsReleased = (Test-BmiPortReleased -Port 8000) -and (Test-BmiPortReleased -Port 8501)
if (-not $portsReleased) {
    Write-Host "One project port is still in use; no unrelated process was terminated." -ForegroundColor Yellow
}

if (-not $failed) {
    Remove-Item -LiteralPath $paths.State -Force -ErrorAction SilentlyContinue
    if (-not $Quiet) { Write-Host "Binance Market Intelligence stopped successfully." -ForegroundColor Green }
    exit 0
}
exit 2
