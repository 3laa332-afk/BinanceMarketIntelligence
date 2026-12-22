$ErrorActionPreference = "Stop"
$projectRoot = Split-Path -Parent $PSScriptRoot
$desktop = [Environment]::GetFolderPath("Desktop")
$shell = New-Object -ComObject WScript.Shell
$icon = Join-Path $env:SystemRoot "System32\SHELL32.dll"

$shortcuts = @(
    @{ Name = "Start Binance Intelligence"; Target = "START_BMI.bat"; IconIndex = 167 },
    @{ Name = "Stop Binance Intelligence"; Target = "STOP_BMI.bat"; IconIndex = 131 },
    @{ Name = "Restart Binance Intelligence"; Target = "RESTART_BMI.bat"; IconIndex = 238 }
)

foreach ($item in $shortcuts) {
    $linkPath = Join-Path $desktop ($item.Name + ".lnk")
    $shortcut = $shell.CreateShortcut($linkPath)
    $shortcut.TargetPath = Join-Path $projectRoot $item.Target
    $shortcut.WorkingDirectory = $projectRoot
    $shortcut.IconLocation = "$icon,$($item.IconIndex)"
    $shortcut.Description = $item.Name
    $shortcut.Save()
    Write-Host "Created: $linkPath"
}
Write-Host "Desktop shortcuts created successfully." -ForegroundColor Green
