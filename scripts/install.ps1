# TharOS installer (per user, no admin). Run it through setup.cmd. Safe to run again: it repairs/updates.
# TharOS runs from this folder. The installer registers it with Windows:
#   Start menu entry "TharOS" · Start with Windows · Apps & Features entry (with Uninstall) · Claude Code hooks
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
function Say($text, $color = 'Gray') { Write-Host $text -ForegroundColor $color }

Say "`nTharOS setup" 'Yellow'
Say "Folder: $root`n"

# 1. Python 3.10+ with tkinter
$py = $null
foreach ($cand in @('py', 'python')) {
    $cmd = Get-Command $cand -ErrorAction SilentlyContinue
    if (-not $cmd) { continue }
    $args_ = if ($cand -eq 'py') { @('-3') } else { @() }
    try {
        $exe = & $cmd.Source @args_ -c "import sys, tkinter; assert sys.version_info >= (3, 10); print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $exe) { $py = $exe.Trim(); break }
    } catch { }
}
if (-not $py) {
    Say "Python 3.10 or newer (with tkinter) was not found. Install it from python.org (tick 'Add to PATH'), then run setup again." 'Red'
    exit 1
}
$pyw = Join-Path (Split-Path $py) 'pythonw.exe'
if (-not (Test-Path $pyw)) { $pyw = $py }
Say "  Python      $py" 'Green'

# 2. Claude Code
$claude = Get-Command claude -ErrorAction SilentlyContinue
if ($claude) { Say "  Claude Code $($claude.Source)" 'Green' }
else { Say "  Claude Code not found on PATH. TharOS needs it for jobs (set CLAUDE_BIN in .env if it lives elsewhere)." 'DarkYellow' }

# 3. Stop a running TharOS (it restarts from the tray at the end) and retire the old Startup shortcut
& $py -c "import sys; sys.path.insert(0, r'$root'); from tharos import app; app.stop()" 2>$null
Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'tharos_tray\.pyw' } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$oldLnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'TharOS Bot.lnk'
if (Test-Path $oldLnk) { Remove-Item $oldLnk -Force; Say "  Removed the old Startup shortcut" }

# 3b. TharOS's own launchers (copies of pythonw.exe named TharOS), so Task Manager says TharOS
& $py "$root\scripts\make_exe.py"
$trayExe = Join-Path (Split-Path $py) 'TharOS.exe'
if (Test-Path $trayExe) { $pyw = $trayExe }

# 4. Settings file
if (-not (Test-Path "$root\.env")) { Copy-Item "$root\.env.example" "$root\.env"; Say "  Created .env (fill it in the settings window)" }

# 5. Start menu
$programs = [Environment]::GetFolderPath('Programs')
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut((Join-Path $programs 'TharOS.lnk'))
$lnk.TargetPath = $pyw                    # TharOS.exe when the launcher could be built
$lnk.Arguments = "`"$root\tharos_tray.pyw`""
$lnk.WorkingDirectory = $root
$lnk.IconLocation = "$root\assets\tharos.ico,0"
$lnk.Description = 'TharOS: Telegram <-> Claude Code on this PC'
$lnk.Save()
Say "  Start menu  TharOS" 'Green'

# 6. Start with Windows (tray + bot, no window)
$runCmd = "`"$pyw`" `"$root\tharos_tray.pyw`" --autostart"
Set-ItemProperty -Path 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name 'TharOS' -Value $runCmd
Say "  Autostart   on (change it in Settings or the tray menu)" 'Green'

# 7. Apps & Features entry
$version = (& $py -c "import sys; sys.path.insert(0, r'$root'); from tharos import __version__; print(__version__)").Trim()
$sizeKB = [int]((Get-ChildItem $root -Recurse -File -ErrorAction SilentlyContinue |
    Where-Object { $_.FullName -notmatch '\\(\.git|state|logs|inbox)\\' } | Measure-Object Length -Sum).Sum / 1KB)
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\TharOS'
New-Item -Path $key -Force | Out-Null
$uninst = "powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$root\scripts\uninstall.ps1`""
@{
    DisplayName = 'TharOS'; DisplayVersion = $version; Publisher = 'TharOS'
    DisplayIcon = "$root\assets\tharos.ico"; InstallLocation = $root
    UninstallString = $uninst; QuietUninstallString = "$uninst -Quiet"
    InstallDate = (Get-Date -Format 'yyyyMMdd'); Comments = 'Telegram <-> Claude Code bridge for this PC'
}.GetEnumerator() | ForEach-Object { Set-ItemProperty -Path $key -Name $_.Key -Value $_.Value }
Set-ItemProperty -Path $key -Name NoModify -Value 1 -Type DWord
Set-ItemProperty -Path $key -Name NoRepair -Value 1 -Type DWord
Set-ItemProperty -Path $key -Name EstimatedSize -Value $sizeKB -Type DWord
Say "  Apps        listed in Settings > Apps as TharOS $version" 'Green'

# 8. Claude Code hooks (session registry, alerts, TharOS brief)
& $py "$root\scripts\install_hooks.py"

# 9. Launch: tray icon + TharOS + the settings window
Start-Process -FilePath $pyw -ArgumentList "`"$root\tharos_tray.pyw`"" -WorkingDirectory $root
Say "`nDone. TharOS is in the taskbar tray (under 'Show hidden icons')." 'Yellow'
Say "Tip: drag its icon onto the taskbar to keep it always visible.`n"
