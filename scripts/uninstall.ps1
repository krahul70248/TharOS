# TharOS uninstaller (run from Settings > Apps > TharOS > Uninstall, or directly).
# Stops TharOS and removes what the installer added. Your files, .env, history and logs stay in the
# folder: delete it yourself to remove everything.
param([switch]$Quiet)
$root = Split-Path -Parent $PSScriptRoot
Add-Type -AssemblyName System.Windows.Forms

if (-not $Quiet) {
    $ok = [System.Windows.Forms.MessageBox]::Show(
        "Uninstall TharOS?`n`nIt stops TharOS and removes its Start menu entry, autostart and Claude Code hooks. " +
        "Your files and settings stay in:`n$root", 'TharOS', 'OKCancel', 'Question')
    if ($ok -ne 'OK') { exit 0 }
}

$py = (Get-Command python -ErrorAction SilentlyContinue).Source
if (-not $py) { $py = (Get-Command py -ErrorAction SilentlyContinue).Source }

# Stop the tray, then the bot (cleanly through its control port, else by force)
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_(tray|settings)\.pyw' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
if ($py) { & $py -c "import sys; sys.path.insert(0, r'$root'); from tharos import app; app.stop()" 2>$null }
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_bot\.py' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

Remove-Item (Join-Path ([Environment]::GetFolderPath('Programs')) 'TharOS.lnk') -Force -ErrorAction SilentlyContinue
Remove-Item (Join-Path ([Environment]::GetFolderPath('Startup')) 'TharOS Bot.lnk') -Force -ErrorAction SilentlyContinue
Remove-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'TharOS' -ErrorAction SilentlyContinue
if ($py) { & $py "$root\scripts\install_hooks.py" --remove | Out-Null }
if ($py) { & $py "$root\scripts\make_exe.py" --remove | Out-Null }
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TharOS' -Recurse -Force -ErrorAction SilentlyContinue

if (-not $Quiet) {
    [System.Windows.Forms.MessageBox]::Show("TharOS was uninstalled.`n`nIts folder is still here:`n$root", 'TharOS') | Out-Null
}
