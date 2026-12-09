$lnk = Join-Path ([Environment]::GetFolderPath('Startup')) "TharOS Bot.lnk"
if (Test-Path $lnk) { Remove-Item $lnk -Force; Write-Host "Autostart removed." } else { Write-Host "No autostart shortcut found." }
