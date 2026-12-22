Set-StrictMode -Version 2.0

function Get-BmiProjectRoot {
    return (Split-Path -Parent $PSScriptRoot)
}

function Get-BmiPaths {
    param([string]$ProjectRoot)
    return @{
        Runtime = Join-Path $ProjectRoot "runtime"
        State = Join-Path $ProjectRoot "runtime\bmi-state.json"
        Logs = Join-Path $ProjectRoot "logs"
        Python = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
    }
}

function Get-BmiState {
    param([string]$StatePath)
    if (-not (Test-Path -LiteralPath $StatePath)) { return $null }
    try {
        return (Get-Content -Raw -Encoding UTF8 -LiteralPath $StatePath | ConvertFrom-Json)
    } catch {
        return $null
    }
}

function Test-BmiProcess {
    param(
        [int]$ProcessId,
        [string]$ProjectRoot,
        [string]$ExpectedMarker,
        [string]$ExpectedStartUtc = ""
    )
    if ($ProcessId -le 0) { return $false }
    try {
        $process = Get-Process -Id $ProcessId -ErrorAction Stop
        if ($null -eq $process) { return $false }
        if ($process.ProcessName -notlike "python*") { return $false }
        if ([string]::IsNullOrWhiteSpace($ExpectedStartUtc)) { return $true }
        $expected = [datetime]::Parse(
            $ExpectedStartUtc,
            [System.Globalization.CultureInfo]::InvariantCulture,
            [System.Globalization.DateTimeStyles]::RoundtripKind
        ).ToUniversalTime()
        $actual = $process.StartTime.ToUniversalTime()
        return [math]::Abs(($actual - $expected).TotalSeconds) -lt 2
    } catch {
        return $false
    }
}

function Get-BmiPortOwner {
    param([int]$Port)
    try {
        $connection = Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop |
            Select-Object -First 1
        if ($null -ne $connection) { return [int]$connection.OwningProcess }
    } catch {
        $line = netstat -ano -p TCP | Select-String -Pattern "LISTENING\s+(\d+)$" |
            Where-Object { $_.Line -match "[:.]$Port\s+" } | Select-Object -First 1
        if ($null -ne $line -and $line.Line -match "LISTENING\s+(\d+)$") {
            return [int]$Matches[1]
        }
    }
    return 0
}

function Wait-BmiHttp {
    param(
        [string]$Url,
        [int]$TimeoutSeconds = 60
    )
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $response = Invoke-WebRequest -UseBasicParsing -Uri $Url -TimeoutSec 3
            if ($response.StatusCode -ge 200 -and $response.StatusCode -lt 400) {
                return $true
            }
        } catch {
            Start-Sleep -Milliseconds 750
        }
    }
    return $false
}

function Get-BmiLogTail {
    param([string]$Path, [int]$Lines = 20)
    if (Test-Path -LiteralPath $Path) {
        return (Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction SilentlyContinue)
    }
    return @("(log file is not available)")
}

function Test-BmiPortReleased {
    param([int]$Port, [int]$TimeoutSeconds = 10)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    do {
        if ((Get-BmiPortOwner -Port $Port) -eq 0) { return $true }
        Start-Sleep -Milliseconds 500
    } while ((Get-Date) -lt $deadline)
    return $false
}
