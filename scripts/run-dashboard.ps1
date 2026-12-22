$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
Set-Location $projectRoot
& ".\.venv\Scripts\streamlit.exe" run "dashboard\app.py"

