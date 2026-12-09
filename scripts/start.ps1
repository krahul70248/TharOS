# Start TharOS in the background (no console window). Safe to run twice: single-instance lock.
$root = Split-Path -Parent $PSScriptRoot
$py = (Get-Command python).Source
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
$bot = Join-Path (Split-Path $py) 'TharOS Bot.exe'   # named launcher (scripts/make_exe.py), if built
if (Test-Path $bot) { $pyw = $bot }
Start-Process -FilePath $pyw -ArgumentList "`"$root\tharos_bot.py`"" -WorkingDirectory $root -WindowStyle Hidden
Write-Host "TharOS started. Logs: $root\logs\tharos.log"
