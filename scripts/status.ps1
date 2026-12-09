# Show whether TharOS is running and the last log lines.
$root = Split-Path -Parent $PSScriptRoot
$procs = Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_bot\.py' }
if ($procs) { $procs | Select-Object ProcessId, @{n='Mode';e={ if ($_.CommandLine -match '--run') {'bot'} else {'supervisor'} }} | Format-Table -AutoSize }
else { Write-Host "TharOS is NOT running." }
if (Test-Path "$root\logs\tharos.log") { Get-Content "$root\logs\tharos.log" -Tail 15 }
