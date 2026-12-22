# BMI Health Check Skill

Purpose: Provide a repeatable Windows PowerShell procedure for diagnosing the project's runtime health.

## Step-by-Step Health Check Commands

### 1. Check Ports 8000, 8501, 3001 Are Listening
```powershell
netstat -ano | Select-String -Pattern "8000|8501|3001"
```

### 2. Identify Processes Using Those Ports (Do Not Terminate)
```powershell
# For each port found in step 1, get the PID and process name
$ports = @(8000, 8501, 3001)
foreach ($port in $ports) {
    $result = netstat -ano | Select-String -Pattern ":$port\s"
    if ($result) {
        $pid = ($result -split '\s+')[-1]
        $process = Get-Process -Id $pid -ErrorAction SilentlyContinue
        if ($process) {
            Write-Host "Port $port: PID=$pid, Process=$($process.ProcessName), Path=$($process.Path)"
        } else {
            Write-Host "Port $port: PID=$pid (process not found)"
        }
    } else {
        Write-Host "Port $port: Not listening"
    }
}
```

### 3. Check FastAPI `/health` Endpoint
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:8000/health" -TimeoutSec 10 -UseBasicParsing
    Write-Host "FastAPI /health: $($resp.StatusCode) - $($resp.Content)"
} catch {
    Write-Host "FastAPI /health: FAILED - $($_.Exception.Message)"
}
```

### 4. Check `/api/content-writer/health`
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:8000/api/content-writer/health" -TimeoutSec 10 -UseBasicParsing
    Write-Host "Content Writer /health: $($resp.StatusCode) - $($resp.Content)"
} catch {
    Write-Host "Content Writer /health: FAILED - $($_.Exception.Message)"
}
```

### 5. Check `/api/square-publisher/health`
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:8000/api/square-publisher/health" -TimeoutSec 10 -UseBasicParsing
    Write-Host "Square Publisher /health: $($resp.StatusCode) - $($resp.Content)"
} catch {
    Write-Host "Square Publisher /health: FAILED - $($_.Exception.Message)"
}
```

### 6. Check `/api/image-studio/providers`
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:8000/api/image-studio/providers" -TimeoutSec 10 -UseBasicParsing
    Write-Host "Image Studio /providers: $($resp.StatusCode) - $($resp.Content)"
} catch {
    Write-Host "Image Studio /providers: FAILED - $($_.Exception.Message)"
}
```

### 7. Verify Streamlit Dashboard Responds
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:8501" -TimeoutSec 15 -UseBasicParsing
    Write-Host "Streamlit Dashboard: $($resp.StatusCode) - ContentLength=$($resp.Content.Length)"
} catch {
    Write-Host "Streamlit Dashboard: FAILED - $($_.Exception.Message)"
}
```

### 8. Verify FreeLLMAPI Local Router Responds
```powershell
try {
    $resp = Invoke-WebRequest -Uri "http://localhost:3001/health" -TimeoutSec 10 -UseBasicParsing
    Write-Host "FreeLLMAPI /health: $($resp.StatusCode) - $($resp.Content)"
} catch {
    Write-Host "FreeLLMAPI /health: FAILED - $($_.Exception.Message)"
}
```

### 9. Inspect `logs/backend-error.log`
```powershell
if (Test-Path "logs/backend-error.log") {
    Get-Content "logs/backend-error.log" -Tail 50
} else {
    Write-Host "logs/backend-error.log: Not found"
}
```

### 10. Distinguish Failure Types

Check response for specific error patterns:
- **Service unavailable**: Connection refused, timeout, 503
- **Provider rate limiting (HTTP 429)**: Response contains "429", "rate limit", "too many requests"
- **Authentication failures**: 401, 403, "unauthorized", "forbidden", "invalid key"
- **Timeout errors**: "timeout", "timed out", "deadline exceeded"
- **Missing dependencies**: ImportError, ModuleNotFoundError, "not found"
- **Memory exhaustion**: "out of memory", "OOM", "memory allocation failed"

### 11. Health Report Format

```
=== BMI Health Report ===
Timestamp: (Get-Date -Format "yyyy-MM-dd HH:mm:ss")
FastAPI (8000): [OK|FAIL] - Details
Streamlit (8501): [OK|FAIL] - Details
FreeLLMAPI (3001): [OK|FAIL] - Details
Content Writer: [OK|FAIL] - Details
Square Publisher: [OK|FAIL] - Details
Image Studio: [OK|FAIL] - Details
Error Log: [CLEAN|WARNINGS|ERRORS] - Top issues
Overall: [HEALTHY|DEGRADED|CRITICAL]
```

## Rules

- Use Windows PowerShell-compatible commands only
- Do not expose API keys or environment variables
- Never read `.env`
- Never terminate processes automatically
- Do not report an endpoint as healthy based only on the port being open
- Verify actual HTTP responses and response contents