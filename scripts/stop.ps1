# Stop TharOS (supervisor + bot).
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_bot\.py' }
if (-not $procs) { Write-Host "TharOS is not running."; exit 0 }
$procs | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue; Write-Host "Stopped PID $($_.ProcessId)" }
