# Start TharOS automatically when you log in to Windows (Startup-folder shortcut, no admin needed).
$root = Split-Path -Parent $PSScriptRoot
$py = (Get-Command python).Source
$pyw = Join-Path (Split-Path $py) "pythonw.exe"
if (-not (Test-Path $pyw)) { $pyw = $py }
$startup = [Environment]::GetFolderPath('Startup')
$lnk = Join-Path $startup "TharOS Bot.lnk"
$sh = New-Object -ComObject WScript.Shell
$s = $sh.CreateShortcut($lnk)
$s.TargetPath = $pyw
$s.Arguments = "`"$root\tharos_bot.py`""
$s.WorkingDirectory = $root
$s.WindowStyle = 7
$s.Description = "TharOS Telegram <-> Claude Code bridge"
$s.Save()
Write-Host "Autostart installed: $lnk"
